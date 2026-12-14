#pragma once
#include <stdint.h>
namespace jw {
// Reconstructed defaults; copy original helper here to preserve exact thresholds/behaviour.
inline bool validCode(bool community,int code){return community?code>=0&&code<=5:code>=0&&code<=5;}
inline bool fresh(bool community,int64_t age){return age>=-5&&age<=(community?120:86400);}
inline const char* label(bool community,int code){
    static const char* c[]={"NORMAL","PEAK WATCH","HIGH DEMAND","PEAK ALERT","DATA GAP","FORECAST UNAVAILABLE"};
    static const char* h[]={"ON TRACK","BUDGET ALERT","TARGET EXCEEDED","HIGH USAGE","DATA UNAVAILABLE","BUDGET RISK"};
    return validCode(community,code)?(community?c[code]:h[code]):"UNKNOWN";
}
struct EntryTracker {
    uint32_t last=0;
    int lastCode=-1;
    bool ingest(uint32_t id,int code,bool requested,int64_t age,bool community=true){
        if(!id||id<=last||!fresh(community,age))return false;
        bool initial=last==0; last=id;
        bool warning=(code==1||code==2||code==5);
        bool previousWarning=(lastCode==1||lastCode==2||lastCode==5);
        if(community || code!=4)lastCode=code;
        return !initial&&(community?(requested&&code==3):(warning&&!previousWarning));
    }
};
}
