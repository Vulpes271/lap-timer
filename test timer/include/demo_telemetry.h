#pragma once
#include <Arduino.h>
#include <cmath>
#include <cstring>
#include "demo_data.h"

// Fixed-width synthetic records let the fixture serve a byte range without
// storing or rebuilding the entire run. The real timer uses ordinary CSV.
class DemoTelemetry {
 public:
  void begin() {
    const char* cursor=DEMO_LAPS_JSON;
    for(unsigned i=0;i<DEMO_LAP_COUNT;++i){
      cursor=strstr(cursor,"\"lapMs\":");
      if(!cursor)return;
      cursor+=8;
      boundaries[i+1]=boundaries[i]+strtoul(cursor,nullptr,10);
    }
    samples=(boundaries[DEMO_LAP_COUNT]+19)/20;
    rows=1+DEMO_LAP_COUNT+samples+(samples+9)/10+2;
  }
  size_t size() const {return rows*width;}
  bool chunk(const String& id,size_t offset,String& data) const {
    if(offset>=size())return false;
    const size_t count=std::min(size_t(8192),size()-offset);
    if(!data.reserve(count))return false;
    while(data.length()<count){
      const size_t position=offset+data.length(),index=position/width,within=position%width;
      char record[width+1];
      row(id,index,record);
      if(!data.concat(record+within,std::min(width-within,count-data.length())))return false;
    }
    return true;
  }
 private:
  static constexpr size_t width=112;
  uint32_t boundaries[DEMO_LAP_COUNT+1]={};
  size_t rows=0,samples=0;
  void gps(uint32_t time,char* data) const {
    unsigned lap=0;
    while(lap+1<DEMO_LAP_COUNT&&time>=boundaries[lap+1])++lap;
    const double progress=double(time-boundaries[lap])/(boundaries[lap+1]-boundaries[lap]);
    const double angle=progress*2*PI;
    const double lane=lap*.000004*std::sin(3*angle);
    const double lat=44.816+(.00104+lane)*std::sin(angle)+.00031*std::sin(2*angle);
    const double lon=12.171+(.00190+lane)*std::cos(angle)+.00021*std::sin(4*angle);
    const double speed=115+28*std::sin(4*angle+lap*.08);
    snprintf(data,width,"GPS,%lu,%lu,%.8f,%.8f,%.3f,nan",(unsigned long)time,(unsigned long)time,lat,lon,speed);
  }
  void row(const String& id,size_t index,char* data) const {
    if(index==0)snprintf(data,width,"LAPTIMER,1,%s,0",id.c_str());
    else if(index<=DEMO_LAP_COUNT){
      snprintf(data,width,"LAP,%lu,%lu,%u",(unsigned long)boundaries[index-1],(unsigned long)boundaries[index],unsigned(index));
    }else if(index==rows-1)snprintf(data,width,"END,0");
    else if(index==rows-2)gps(boundaries[DEMO_LAP_COUNT],data);
    else {
      const size_t packet=index-DEMO_LAP_COUNT-1;
      const size_t group=packet/11, within=packet%11;
      const uint32_t time=uint32_t(group*200+(within?within-1:0)*20);
      if(!within)gps(time,data);
      else {
        const double phase=time*.00055;
        const double lean=38*std::sin(phase),accel=.48*std::sin(phase*1.65),yaw=40*std::sin(phase+.12);
        snprintf(data,width,"IMU,%lu,%lu,1,%.3f,0,%.4f,%.3f,%.4f,0,1,0,0,%.3f",
          (unsigned long)time,(unsigned long)(time*1000),lean,accel,yaw,accel,yaw);
      }
    }
    memset(data+strlen(data),' ',width-1-strlen(data));
    data[width-1]='\n';data[width]=0;
  }
};
