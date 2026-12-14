#include <Arduino.h>
#include <M5Unified.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <WiFiManager.h>
#include <ArduinoJson.h>
#include <time.h>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include "alert_logic.h"
#include "occupancy.h"
#include "config.h"
#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

struct Channel { const char* name; unsigned long id; const char* key; };
const Channel channels[] = {{"Community",COMMUNITY_ID,COMMUNITY_READ_KEY},{"H00",H00_ID,H00_READ_KEY},{"H01",H01_ID,H01_READ_KEY},{"H12",H12_ID,H12_READ_KEY}};
constexpr uint32_t POLL_MS=5000;
constexpr uint16_t JW_WHITE=0xFFFF, JW_MUTED=0xAD75, JW_BLACK=0x0000, JW_GREEN=0x07E0, JW_YELLOW=0xFFE0, JW_ORANGE=0xFD20, JW_RED=0xF800, JW_CYAN=0x07FF;
struct Snapshot { uint32_t id=0; int code=-1; double f[8]; int64_t created=0; String status; Snapshot(){for(double &v:f)v=NAN;} };
Snapshot snapshots[4];
jw::EntryTracker trackers[4];
String errors[4];
int active=0, home=2;
bool firstPoll=true, longHandled=false;
uint32_t lastPoll=0,lastReconnect=0,lastDraw=0,btnBStart=0;
bool bDown=false;

bool configured(int i) { return channels[i].id>0 && strlen(channels[i].key)>0; }
void line(int y, const String& s, uint16_t color=JW_WHITE, int size=1) {
    M5.Display.setTextSize(size); M5.Display.setTextColor(color, JW_BLACK); M5.Display.setCursor(5,y); M5.Display.print(s);
}
void message(const String& a,const String& b,const String& c="") {
    M5.Display.fillScreen(JW_BLACK); line(5,"JimatWatt",JW_CYAN,2); line(40,a,JW_WHITE,1); line(60,b,JW_MUTED,1); line(80,c,JW_MUTED,1);
}
void portal(bool force) {
    message("Wi-Fi setup", "Join JimatWatt-Setup", "Open 192.168.4.1");
    WiFi.mode(WIFI_STA);
    WiFiManager wm; wm.setDebugOutput(false); wm.setConfigPortalTimeout(120); wm.setConnectTimeout(15);
    bool ok=force ? wm.startConfigPortal("JimatWatt-Setup",SETUP_AP_PASSWORD) : wm.autoConnect("JimatWatt-Setup",SETUP_AP_PASSWORD);
    Serial.println(ok?"Wi-Fi connected":"Wi-Fi setup ended; hold B to retry");
    if(WiFi.status()==WL_CONNECTED) configTime(0,0,"pool.ntp.org","time.google.com");
    firstPoll=true;
}
// Parse ISO UTC timestamp from ThingSpeak. No use of the historical replay time for freshness.
int64_t parseTime(const char* s) {
    if(!s)return 0;
    int y,m,d,h,mi,se; if(sscanf(s,"%d-%d-%dT%d:%d:%d",&y,&m,&d,&h,&mi,&se)!=6)return 0;
    if(y<2020||y>2100||m<1||m>12||d<1||d>31||h<0||h>23||mi<0||mi>59||se<0||se>60)return 0;
    struct tm t={};t.tm_year=y-1900;t.tm_mon=m-1;t.tm_mday=d;t.tm_hour=h;t.tm_min=mi;t.tm_sec=se;t.tm_isdst=0;
    return static_cast<int64_t>(mktime(&t));
}
int64_t nowUtc(){return static_cast<int64_t>(time(nullptr));}
bool clockReady(){return nowUtc()>1700000000LL;}
double num(JsonVariantConst v) {
    if(v.isNull()||v.is<bool>()) return NAN;
    if(v.is<const char*>()) {const char* s=v.as<const char*>();if(!s||!*s)return NAN;char* end=nullptr;double x=strtod(s,&end);return end!=s&&*end=='\0'&&std::isfinite(x)?x:NAN;}
    if(v.is<double>()||v.is<long>()){double x=v.as<double>();return std::isfinite(x)?x:NAN;}
    return NAN;
}
String val(double x,int digits=2){return std::isfinite(x)?String(x,digits):String("--");}
uint16_t statusColor(bool c,int code){if(code==0)return JW_GREEN;if(code==1)return c?JW_YELLOW:JW_RED;if(code==2)return c?JW_ORANGE:JW_RED;if(c&&code==3)return JW_RED;if(!c&&code==3)return JW_YELLOW;if(!c&&code==5)return JW_ORANGE;return JW_MUTED;}
void show() {
    bool c=active==0;const Snapshot& s=snapshots[active];int h=M5.Display.height();
    M5.Display.fillScreen(JW_BLACK);line(3,c?"JimatWatt Community":String("JimatWatt Home ")+channels[active].name,JW_CYAN);
    if(!configured(active)){line(28,"CHANNEL NOT CONFIGURED",JW_MUTED,1);line(h-12,"A: mode  B: house / setup",JW_MUTED);return;}
    if(WiFi.status()!=WL_CONNECTED){line(25,"WIFI OFFLINE",JW_ORANGE,2);line(52,"Hold B for Wi-Fi setup",JW_MUTED);return;}
    if(!clockReady()){line(25,"SYNCING CLOCK",JW_YELLOW,2);line(52,"Waiting for NTP (TLS)",JW_MUTED);return;}
    if(errors[active].length()){line(23,"CLOUD ERROR",JW_ORANGE,2);line(52,errors[active],JW_MUTED);line(h-12,"Retrying automatically",JW_MUTED);return;}
    if(!s.id){line(25,"WAITING FOR DATA",JW_MUTED,2);line(52,"Publish from dashboard",JW_MUTED);return;}
    int64_t age=nowUtc()-s.created;
    if(!jw::fresh(c,age)){line(25,"STALE DATA",JW_ORANGE,2);line(52,"Publish a new snapshot",JW_MUTED);line(70,String("Last entry #")+s.id,JW_MUTED);line(h-12,"A: mode  B: house / setup",JW_MUTED);return;}
    uint16_t color=statusColor(c,s.code);const char* title=jw::label(c,s.code);
    line(20,title,color,strlen(title)>18?1:2);
    if(c){
        line(45,val(s.f[3])+" kW",JW_WHITE,3);
        line(72,String("Risk: ")+val(s.f[4],1)+"%  +30m: "+val(s.f[6])+"kW",JW_MUTED);
        line(88,s.code==3?"Reduce usage now":s.code==2?"Reduce flexible loads":s.code==1?"Delay heavy usage":s.code==0?"Demand within threshold":"Check data availability",color);
    }else{
        line(45,val(s.f[2],1)+" / "+val(s.f[1],0)+" kWh",JW_WHITE,2);
        line(67,String("Used: ")+val(s.f[0],1)+" kWh",JW_MUTED);
        line(83,String("Daily limit: ")+val(s.f[4])+" kWh",color);
        line(97,String("Tomorrow: ")+val(s.f[3])+" kWh",JW_MUTED);
    }
    line(h-26,String("Room: ")+occupancyLabel()+"  #"+s.id,JW_MUTED);
    line(h-12,"A: mode  B: house / setup",JW_MUTED);
}
void poll() {
    int i=active; if(!configured(i)||WiFi.status()!=WL_CONNECTED||!clockReady())return;
    WiFiClientSecure tls;tls.setCACert(THINGSPEAK_CA_PEM);tls.setHandshakeTimeout(5);
    HTTPClient http;http.setConnectTimeout(4000);http.setTimeout(4000);
    // ThingSpeak read key is sent only over verified TLS; never print URL.
    String url=String("https://api.thingspeak.com/channels/")+channels[i].id+"/feeds/last.json?api_key="+channels[i].key+"&status=true";
    if(!strlen(THINGSPEAK_CA_PEM)){errors[i]="Configure cloud CA";return;}
    if(!http.begin(tls,url)){errors[i]="HTTPS init failed";return;}
    int rc=http.GET(); if(rc!=200){http.end();errors[i]=rc>0?String("HTTP ")+rc:String("Network/TLS ")+rc;Serial.printf("%s read failed: %d\n",channels[i].name,rc);return;}
    String body=http.getString();http.end();JsonDocument doc;
    if(deserializeJson(doc,body)||!doc.is<JsonObject>()){errors[i]="Invalid JSON / no feed";return;}
    Snapshot s;double id=num(doc["entry_id"]);double code=num(doc["field6"]);
    if(!std::isfinite(id)||id<1||id>4294967295.0||floor(id)!=id||!std::isfinite(code)||floor(code)!=code||code<0||code>5||!jw::validCode(i==0,(int)code)){errors[i]="No feed / invalid alert code";return;}
    s.id=(uint32_t)id;s.code=(int)code;s.created=parseTime(doc["created_at"].as<const char*>());if(!s.created){errors[i]="Invalid cloud timestamp";return;}
    for(int j=0;j<8;j++){String key=String("field")+(j+1);s.f[j]=num(doc[key]);}
    if(i==0 && s.code<=3 && !std::isfinite(s.f[3])){errors[i]="Missing combined demand";return;}
    if(i!=0 && s.code!=4 && (!std::isfinite(s.f[1])||!std::isfinite(s.f[2]))){errors[i]="Missing budget fields";return;}
    const char* st=doc["status"].as<const char*>();if(st)s.status=st;
    snapshots[i]=s;errors[i]="";
    bool buzz=trackers[i].ingest(s.id,s.code,s.f[7]==1,nowUtc()-s.created,i==0);
    if(buzz) M5.Speaker.tone(2400,300);
    Serial.printf("%s entry=%lu code=%d age=%ld buzzer=%d\n",channels[i].name,(unsigned long)s.id,s.code,(long)(nowUtc()-s.created),(int)buzz);
}
void setup(){
    auto cfg=M5.config();M5.begin(cfg);Serial.begin(115200);M5.Display.setRotation(1);M5.Display.setTextWrap(false);M5.Display.setBrightness(120);M5.Speaker.begin();M5.Speaker.setVolume(70);
    for(int i=1;i<4;i++)if(configured(i)){home=i;break;}
    message("Starting...","Connecting Wi-Fi");WiFi.mode(WIFI_STA);WiFi.setAutoReconnect(true);
    if(strlen(WIFI_SSID)){WiFi.begin(WIFI_SSID,WIFI_PASSWORD);uint32_t start=millis();while(WiFi.status()!=WL_CONNECTED&&millis()-start<15000){delay(100);}if(WiFi.status()!=WL_CONNECTED)portal(false);}
    else portal(false);
    configTime(0,0,"pool.ntp.org","time.google.com");setenv("TZ","UTC0",1);tzset();occupancyBegin();show();
}
void loop(){
    M5.update();uint32_t now=millis();
    if(M5.BtnA.wasPressed()){active=active==0?home:0;firstPoll=true;show();}
    bool down=M5.BtnB.isPressed();
    if(down&&!bDown){btnBStart=now;longHandled=false;}
    if(down&&!longHandled&&now-btnBStart>=1800){longHandled=true;portal(true);show();}
    if(!down&&bDown&&!longHandled&&active!=0){for(int n=1;n<=3;n++){int k=1+(home-1+n)%3;if(configured(k)){home=k;active=k;break;}}firstPoll=true;show();}
    bDown=down;
    if(WiFi.status()!=WL_CONNECTED && now-lastReconnect>=15000){lastReconnect=now;WiFi.reconnect();}
    if((firstPoll||now-lastPoll>=POLL_MS)&&!down){firstPoll=false;poll();lastPoll=millis();show();lastDraw=lastPoll;}
    else if(now-lastDraw>=1000){lastDraw=now;show();}
    occupancyTick();
    delay(25);
}
