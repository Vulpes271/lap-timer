#pragma once
#include <WiFi.h>
#include <WebServer.h>
#include <SPIFFS.h>
#include <Preferences.h>
#include <esp_partition.h>
#include <algorithm>
#include "paddock_state.h"
#include "lap_timing.h"
#include "analysis_logger.h"

// Times are mirrored to SPIFFS and the independent SD recording.
// Read-only HTTP is enabled in the paddock, never during riding.
class PhoneLink {
  struct Header {
    uint32_t magic = 0x4c415031, id = 0, day = 0, number = 0, startUtcMs = 0;
    char track[64] = {};
  };
  struct Lap { uint32_t total, sectors[3]; };
  WebServer server_{80};
  PaddockState motion_;
  Header active_;
  String device_, ssid_, password_, path_;
  bool mounted_ = false, radio_ = false, trip_ = false, error_ = false, writeFailed_ = false;
  uint32_t scope_ = 0, retryAt_ = 0, benchAt_ = 0;
  bool bench_ = false;
  unsigned lapCount_ = 0;
  AnalysisLogger* logger_ = nullptr;
  char rows_[448] = {};
  size_t used_ = 0;
  uint32_t telemetryId_ = 0, droppedRows_ = 0, rowCount_ = 0, lapStarted_ = 0, activeAt_ = 0;
  bool closing_ = false, haveLapStart_ = false;

  static String quoted(const char* value) {
    String out = "\"";
    for (; *value; ++value) {
      if (*value == '"' || *value == '\\') out += '\\';
      if (uint8_t(*value) >= 32) out += *value;
    }
    return out + '"';
  }
  static String path(uint32_t id) { return "/phone-" + String(id) + ".bin"; }
  void telemetryPath(const Header& h,char (&name)[96]) {
    snprintf(name,sizeof(name),"/telemetry/%s-%lu-%lu-%lu.csv",device_.c_str(),
      (unsigned long)h.day,(unsigned long)h.startUtcMs,(unsigned long)h.id);
  }
  static bool number(const String& arg,uint32_t& result) {
    if(!arg.length()||arg.length()>10)return false;
    uint64_t value=0;
    for(unsigned i=0;i<arg.length();++i){
      if(!isDigit(arg[i]))return false;
      value=value*10+(arg[i]-'0');
    }
    if(value>UINT32_MAX)return false;
    result=uint32_t(value);return true;
  }
  bool header(File& file, Header& h) {
    return file && file.size() >= sizeof(h) && file.read((uint8_t*)&h, sizeof(h)) == sizeof(h)
        && h.magic == 0x4c415031 && h.id && h.track[63] == 0;
  }
  String summary(const Header& h, size_t bytes) {
    return "{\"id\":" + String(h.id) + ",\"day\":" + String(h.day) +
      ",\"number\":" + String(h.number) + ",\"startUtcMs\":" + String(h.startUtcMs) +
      ",\"track\":" + quoted(h.track) + ",\"lapCount\":" + String((bytes-sizeof(Header))/sizeof(Lap)) + "}";
  }
  void respond(const String& body, int status = 200) {
    server_.sendHeader("Cache-Control", "no-store");
    server_.send(status, "application/json", body);
  }
  void sessions() {
    if (!mounted_) { respond("{\"error\":\"storage_unavailable\"}",503); return; }
    String body = "{\"version\":1,\"device\":" + quoted(device_.c_str()) +
      ",\"storageError\":" + (error_ ? "true" : "false") + ",\"sessions\":[";
    File root = SPIFFS.open("/"); bool first = true;
    for (File f = root.openNextFile(); f; f = root.openNextFile()) {
      if (!String(f.name()).startsWith("/phone-") && !String(f.name()).startsWith("phone-")) { f.close(); continue; }
      Header h;
      if (header(f,h)) { if (!first) body += ','; body += summary(h,f.size()); first=false; }
      f.close();
    }
    body += "]}"; respond(body);
  }
  void laps() {
    uint32_t id;
    if (!number(server_.arg("id"),id)) { respond("{}",400); return; }
    File f = SPIFFS.open(path(id),FILE_READ); Header h;
    if (!header(f,h)) { respond("{}",404); return; }
    String body = "{\"session\":" + summary(h,f.size()) + ",\"laps\":[";
    Lap lap; unsigned n = 0;
    while (f.read((uint8_t*)&lap,sizeof(lap)) == sizeof(lap)) {
      if(n) body += ',';
      body += "{\"number\":" + String(++n) + ",\"lapMs\":" + String(lap.total) +
        ",\"sectorsMs\":[" + String(lap.sectors[0]) + ',' + String(lap.sectors[1]) + ',' + String(lap.sectors[2]) + "]}";
    }
    f.close(); respond(body+"]}");
  }
  void telemetry() {
    uint32_t id,offset=0;
    if(!number(server_.arg("id"),id)||(server_.hasArg("offset")&&!number(server_.arg("offset"),offset))){
      respond("{}",400);return;
    }
    File archive=SPIFFS.open(path(id),FILE_READ);Header h;
    if(!header(archive,h)){respond("{}",404);return;}
    archive.close();
    if(telemetryId_==id){respond("{}",409);return;}
    char name[96];telemetryPath(h,name);
    String body;size_t total=0;
    const int status=logger_->ready?logger_->readTelemetry(name,id,offset,body,total):404;
    if(status!=200){respond("{}",status);return;}
    server_.sendHeader("X-Telemetry-Size",String(total));
    server_.sendHeader("Cache-Control","no-store");
    server_.send(200,"text/csv",body);
  }
  void flushRows() {
    if(!used_)return;
    if(!logger_->telemetryRows(telemetryId_,rows_))droppedRows_+=rowCount_;
    used_=rowCount_=0;rows_[0]=0;
  }
  void row(const char* line) {
    if(!telemetryId_||closing_)return;
    const size_t length=strlen(line);
    if(used_+length>=sizeof(rows_))flushRows();
    if(length>=sizeof(rows_)){++droppedRows_;return;}
    memcpy(rows_+used_,line,length+1);used_+=length;++rowCount_;
  }
  void finishTelemetry() {
    if(!telemetryId_)return;
    closing_=true;
    flushRows();
    if(!logger_->ready||logger_->telemetryStop(telemetryId_,droppedRows_)){
      telemetryId_=0;closing_=false;
    }
  }
  bool start(uint32_t day, uint32_t utc, uint32_t at, const char* track, uint32_t scope) {
    uint32_t maxId=0, number=0;
    if(mounted_) {
      File root=SPIFFS.open("/");
      for(File f=root.openNextFile();f;f=root.openNextFile()) {
        Header h;
        if(header(f,h)) { maxId=std::max(maxId,h.id); if(h.day==day) number=std::max(number,h.number); }
        f.close();
      }
    }
    active_=Header(); active_.id=maxId+1; active_.number=number+1;
    active_.day=day; active_.startUtcMs=utc;
    strlcpy(active_.track,track,sizeof(active_.track));
    bool archived=false;
    if(mounted_) {
      while(active_.id && SPIFFS.exists(path(active_.id))) ++active_.id;
      if(active_.id) {
        path_=path(active_.id);
        File f=SPIFFS.open(path_,FILE_WRITE);
        archived=f && f.write((uint8_t*)&active_,sizeof(active_))==sizeof(active_);
        if(f)f.close();
        if(!archived)SPIFFS.remove(path_);
      }
    }
    if(!archived){
      error_=true;
      active_.id=esp_random()|0x80000000UL;
    }
    scope_=scope;trip_=true;lapCount_=0;writeFailed_=!archived;
    haveLapStart_=false;activeAt_=at;
    if(logger_->ready&&!telemetryId_){
      char name[96];telemetryPath(active_,name);
      const String metadata="{\"device\":"+quoted(device_.c_str())+",\"session\":"+summary(active_,sizeof(Header))+"}";
      if(logger_->telemetryStart(active_.id,name,at,metadata.c_str())){telemetryId_=active_.id;droppedRows_=0;}
    }
    Serial.printf("PHONE: session %lu day %lu\n",(unsigned long)active_.number,(unsigned long)day);
    return true;
  }
 public:
  void begin(AnalysisLogger& logger) {
    logger_=&logger;
    // Dedicated internal SPIFFS partition; never formats or accesses the SD card.
    mounted_=SPIFFS.begin(false);
    // Initialize only an erased partition. A corrupt archive is preserved.
    if(!mounted_) {
      const esp_partition_t* partition=esp_partition_find_first(ESP_PARTITION_TYPE_DATA,ESP_PARTITION_SUBTYPE_DATA_SPIFFS,nullptr);
      uint8_t bytes[256]; bool erased=partition!=nullptr;
      for(size_t offset=0;erased && offset<partition->size;offset+=sizeof(bytes)) {
        if(esp_partition_read(partition,offset,bytes,sizeof(bytes))!=ESP_OK) { erased=false; break; }
        for(auto byte:bytes) if(byte!=0xff) { erased=false; break; }
      }
      if(erased && SPIFFS.format()) mounted_=SPIFFS.begin(false);
    }
    device_=String((uint32_t)(ESP.getEfuseMac()>>16),HEX); device_.toUpperCase();
    ssid_="LapTimer-"+device_;
    Preferences prefs; prefs.begin("phone-link",false);
    password_=prefs.getString("password","");
    if(password_.length()<12) { char key[17]; snprintf(key,sizeof(key),"%08lx%08lx",(unsigned long)esp_random(),(unsigned long)esp_random()); password_=key; prefs.putString("password",password_); }
    prefs.end();
    WiFi.persistent(false); WiFi.mode(WIFI_OFF);
    server_.on("/api/v1/sessions",HTTP_GET,[this](){sessions();});
    server_.on("/api/v1/laps",HTTP_GET,[this](){laps();});
    server_.on("/api/v1/telemetry",HTTP_GET,[this](){telemetry();});
    server_.onNotFound([this](){respond("{}",404);});
    Serial.printf("PHONE: SSID=%s PASSWORD=%s IP=192.168.4.1 archive=%s\n",ssid_.c_str(),password_.c_str(),mounted_?"OK":"FAILED");
  }
  bool observe(const Timing::Fix& fix, uint32_t day, uint32_t scope, const char* track) {
    const bool wasStopped=motion_.stopped;
    const bool good=fix.valid && fix.satellites>=4 && fix.hdop>0 && fix.hdop<=3;
    if(good&&fix.speedKmh>5)bench_=false;
    motion_.observe(fix.receivedMs,good,fix.latitude,fix.longitude,fix.speedKmh);
    if (trip_ && (day!=active_.day || scope!=scope_ || (!wasStopped && motion_.stopped))) endTrip();
    if (good && !motion_.stopped && fix.speedKmh>5 && !trip_) start(day,fix.utcMs,fix.receivedMs,track,scope);
    return !wasStopped && motion_.stopped;
  }
  void endTrip() {
    trip_=false;haveLapStart_=false;finishTelemetry();
  }
  void gps(const Timing::Fix& fix,double course) {
    if(!trip_||!telemetryId_||!fix.valid||fix.satellites<4||fix.hdop<=0||fix.hdop>3)return;
    char line[144];
    snprintf(line,sizeof(line),"GPS,%lu,%lu,%.8f,%.8f,%.3f,%.2f\n",
      (unsigned long)fix.receivedMs,(unsigned long)fix.utcMs,fix.latitude,fix.longitude,fix.speedKmh,course);
    row(line);
  }
  void imu(uint32_t at,uint32_t us,bool valid,double lean,double pitch,double accel,double yaw,
           double ax,double ay,double az,double gx,double gy,double gz) {
    if(!trip_||!telemetryId_||at-activeAt_>2147483647UL)return;
    char line[184];
    snprintf(line,sizeof(line),"IMU,%lu,%lu,%u,%.3f,%.3f,%.4f,%.3f,%.4f,%.4f,%.4f,%.3f,%.3f,%.3f\n",
      (unsigned long)at,(unsigned long)us,valid,lean,pitch,accel,yaw,ax,ay,az,gx,gy,gz);
    row(line);
  }
  void timing(Timing::Event event, const Timing::LapTimer& timer) {
    if(event==Timing::Event::Interrupted){haveLapStart_=false;return;}
    if(event==Timing::Event::Started||event==Timing::Event::LapRestarted){
      lapStarted_=timer.lastCrossingReceivedMs();haveLapStart_=true;return;
    }
    if(event!=Timing::Event::LapCompleted || !trip_) return;
    // Bound a single response and reject overflow explicitly, preserving old laps.
    if(lapCount_>=512) { error_=true; return; }
    Lap lap{uint32_t(std::lround(timer.lastLapMs())),{}};
    for(unsigned i=0;i<3;++i) lap.sectors[i]=uint32_t(std::lround(timer.lastSectorMs(i)));
    if(!writeFailed_) {
      File f=SPIFFS.open(path_,FILE_APPEND);
      if(!f || f.write((uint8_t*)&lap,sizeof(lap))!=sizeof(lap)) { error_=true; writeFailed_=true; }
      if(f)f.close();
    }
    const uint32_t crossing=timer.lastCrossingReceivedMs();
    ++lapCount_;
    if(telemetryId_&&!closing_) {
      char line[112];
      snprintf(line,sizeof(line),"LAP,%lu,%lu,%u,%lu,%lu,%lu,%lu\n",
        (unsigned long)(haveLapStart_?lapStarted_:crossing),(unsigned long)crossing,lapCount_,
        (unsigned long)lap.total,(unsigned long)lap.sectors[0],(unsigned long)lap.sectors[1],(unsigned long)lap.sectors[2]);
      flushRows();
      if(!logger_->telemetryRows(telemetryId_,line,true))++droppedRows_;
    }
    lapStarted_=crossing;haveLapStart_=true;
  }
  void bench(bool enable,uint32_t now) {
    if(enable&&trip_){Serial.println("PHONE BENCH: rejected during ride");return;}
    bench_=enable;benchAt_=now;
    if(enable&&!radio_)retryAt_=now-5000;
    Serial.printf("PHONE BENCH: %s\n",enable?"enabled for 120 s":"off");
  }
  void checkHttp() {
    if(!radio_){Serial.println("PHONE HTTP: radio off");return;}
    WiFiClient client;
    if(!client.connect(IPAddress(127,0,0,1),80,900)){Serial.println("PHONE HTTP: connection failed");return;}
    client.print("GET /api/v1/sessions HTTP/1.1\r\nHost: 192.168.4.1\r\nConnection: close\r\n\r\n");
    const uint32_t started=millis();
    while(!client.available()&&millis()-started<1200){server_.handleClient();delay(1);}
    char status[48]={};
    if(client.available())client.readBytesUntil('\n',status,sizeof(status)-1);
    Serial.printf("PHONE HTTP: %s\n",status[0]?status:"no response");
    client.stop();
  }
  void poll(uint32_t now) {
    if(closing_)finishTelemetry();
    motion_.poll(now);
    if(bench_&&now-benchAt_>=120000)bench_=false;
    const bool allowed=motion_.stopped||bench_;
    if(radio_ && !allowed) { server_.stop(); WiFi.softAPdisconnect(true); WiFi.mode(WIFI_OFF); radio_=false; }
    if(!radio_ && allowed && uint32_t(now-retryAt_)>=5000) {
      retryAt_=now; WiFi.mode(WIFI_AP);
      radio_=WiFi.softAP(ssid_.c_str(),password_.c_str(),1,false,1);
      if(radio_) { server_.begin(); Serial.printf("PHONE: Wi-Fi ready %s\n",ssid_.c_str()); }
    }
    if(radio_) server_.handleClient();
  }
};
