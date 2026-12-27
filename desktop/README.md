# Lap Timer za Windows

Računalniška aplikacija deluje na Windows 10 in 11. Vmesnik se privzeto odpre v samostojnem oknu Microsoft Edge. Uporablja lokalni strežnik na `127.0.0.1` in bazo `%LOCALAPPDATA%\LapTimerDesktop\LapTimer.sqlite`.

- Izvorna različica s Python 3.11 ali novejšim: odpri `Lap Timer.cmd`.
- Preizkus v privzetem brskalniku: odpri `Lap Timer - brskalnik.cmd`.
- Windows paket: razširi `LapTimer-Windows-x64.zip` in odpri `LapTimer.exe` ali `Odpri v brskalniku.cmd`. Za ponovno gradnjo na Windows zaženi `build-windows.ps1` z nameščenim 64-bitnim CPythonom 3.11 ali novejšim.

V **Analiza → Preizkus z 10 krogi** lahko preizkusiš celoten prikaz brez timerja, računa ali interneta.

## Prenos vožnje

1. Na timer naloži posodobljeni firmware in vstavi kartico microSD. V boksih počakaj, da mirujoč timer vključi svoj Wi-Fi. Produkcijski timer uporablja SSID `LapTimer-…` in naslov `192.168.4.1`.
2. Na računalniku izberi **Poveži timer**. Vpiši SSID in geslo ter pritisni **Poveži Wi-Fi in preberi vožnje**. Če si se na omrežje že povezal v Windows, izberi **Preberi vožnje**.
3. Pri vožnji klikni **Prenesi**. Prenos iste vožnje osveži obstoječi zapis. Starejši firmware in vožnje brez kartice SD lahko posredujejo čase ter sektorje.
4. Za Google Drive se po prenosu po potrebi spet poveži z omrežjem, ki ima internet.

Testni firmware iz mape `test timer` posreduje osem simuliranih krogov s časi, sledjo GPS in simuliranim IMU pri 50 Hz. Wi-Fi je `LapTimer-TEST`, geslo `testtimer123`.

## Uvoz s kartice microSD

1. Po vožnji v mirujočem timerju počakaj približno 30 sekund, da se zapis zaključi, nato ga ugasni.
2. Prestavi microSD v računalnik. V **Analiza → Uvozi s kartice SD** izberi mapo **telemetry** ali posamezne CSV datoteke. Aplikacija jih prebere neposredno s kartice.
3. Ista vožnja se pri ponovnem uvozu ali poznejšem Wi-Fi prenosu ujema po napravi in ID-ju. Posodobljeni timer zapiše uradne čase in sektorje skupaj z GPS/IMU podatki. Starejši CSV iz mape `telemetry` vsebuje oceno časa brez uradnih sektorjev. Dnevniki iz mape `sessions` so uporabni, kadar vsebujejo zaključene kroge.

## Primerjava krogov

- Označi kroge v tabeli. Grafi primerjajo hitrost, nagib, vzdolžni pospešek in časovno razliko glede na referenčni krog. Kazalec v grafu pokaže pripadajoče točke na zemljevidu. Časovna razlika je ocena pri enakem deležu prevožene poti.
- **3 sektorji timerja** uporabi uradne čase sektorjev. **12 / 24 odsekov GPS** postavi skupne prečne točke na referenčnem krogu in izmeri prehode drugih izbranih krogov. Za ta način je potrebna celotna sled in prehod vseh točk. Teoretični čas je vsota najhitrejših odsekov. Njihove linije so zelene.
- **Zaviranje / pospešek** na najhitrejšem razpoložljivem izbranem krogu označi vztrajnejše upočasnjevanje in pospeševanje po IMU. To sta oceni iz vzdolžnega pospeška. Za položaj ročice plina ali pritisk na zavoro bi potrebovali neposredni signal.
- Pravi timer cilja na **250 Hz IMU** in **5 Hz GPS**. Aplikacija izračuna prikazano frekvenco iz dejanskih časovnih oznak. GPS točke ostanejo sidra za vmesno oceno krivulje na osnovi zasuka in nagiba. Pri vrzelih se črta prekine. Za nagib in vzdolžni pospešek umeri IMU na nameščenem timerju.

Prek serijskega terminala pri 115200 baud ukaz `imu rate` pokaže frekvenco svežih vzorcev, napake I²C in izpade v čakalni vrsti. Za preizkus na mizi lahko z `wifi test` za dve minuti vključiš omrežje timerja brez satelitskega položaja. `wifi check` preveri HTTP na timerju, `wifi stop` pa zaključi preizkus.

## Garaža in kopije

**Garaža** omogoča registracijo, iskanje in urejanje gume, vključno s kodo, dimenzijo, zmesjo, DOT, kilometri in ceno. Montirane gume ohranijo povezavo z motorjem. Montažo in zgodovino menjav vodi Android aplikacija.

**Varnostne kopije** omogočajo izvoz SQLite ter obnovo lokalne kopije. Za prenos evidence med Androidom in računalnikom uporabi Androidov JSON izvoz/obnovo. Uvoz JSON zamenja shranjeni Androidov posnetek. Namizna telemetrija ostane v namizni bazi. Pred obnovo SQLite se obstoječa baza shrani v `Pred-obnovo.sqlite`.

### Prva povezava Google računa

1. V projektu v Google Cloud omogoči **Google Drive API** ter nastavi zaslon za soglasje OAuth. Če je projekt v načinu Testing, dodaj svoj račun med testne uporabnike.
2. Ustvari OAuth odjemalca vrste **Desktop app** in prenesi njegov JSON. [Googlova navodila za namizni OAuth](https://developers.google.com/identity/protocols/oauth2/native-app)
3. V **Varnostne kopije → Nastavitev Google OAuth** izberi to datoteko. Izberi **Dodaj Google račun** in potrdi dostop v privzetem brskalniku.
4. Izberi **Shrani bazo na Drive**. Aplikacija v Drive naloži datirano datoteko `LapTimer_….sqlite`. **Prikaži kopije** omogoča ponovno izbiro in obnovo.

Uporablja se dovoljenje Drive za datoteke te aplikacije. Izbira računa se na Windows hrani zaščitena z uporabnikovim računom Windows. Kopije se ustvarijo ob pritisku na gumb. [Googlova pojasnila o dovoljenjih Drive](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)
