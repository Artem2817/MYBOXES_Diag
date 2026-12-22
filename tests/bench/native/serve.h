#pragma once
#include <stdio.h>
#include <string.h>
// Simple host-only pipe: exercise the real loops and their real serial frames.
inline int native_serve() {
 char line[16384];
 while(fgets(line,sizeof(line),stdin)) {
  unsigned value=0,port=0; char data[12000]{};
  if(sscanf(line,"tick %u",&value)==1) fake_ms=value;
  else if(sscanf(line,"txlimit %u %u",&port,&value)==2 && port<6) AP_HAL::instance.uarts[port].tx_limit=value;
  else if(sscanf(line,"pads %u %u",&value,&port)==2) { fake_pads[GPIOD][3]=value; fake_pads[GPIOE][10]=port; }
  else if(sscanf(line,"rx %u %11999s",&port,data)==2 && port<6) {
   for(size_t i=0;i+1<strlen(data);i+=2) { unsigned b=0; sscanf(data+i,"%2x",&b); AP_HAL::instance.uarts[port].rx.push_back(b); }
  } else if(!strncmp(line,"exit",4)) break;
  if(AP_HAL::scheduler.timer) AP_HAL::scheduler.timer();
  loop();
  printf("{\"ports\":{");
  for(unsigned p=0;p<6;p++) {
   auto &tx=AP_HAL::instance.uarts[p].tx;
   printf("%s\"%u\":\"",p?",":"",p);
   for(auto b:tx) printf("%02x",b);
   printf("\""); tx.clear();
  }
  printf("},\"rts\":[%u,%u]}\n",unsigned(fake_pads[GPIOD][4]),unsigned(fake_pads[GPIOE][9])); fflush(stdout);
 }
 return 0;
}
