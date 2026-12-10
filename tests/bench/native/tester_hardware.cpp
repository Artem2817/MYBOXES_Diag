#include "hardware.cpp"
const AP_HAL::HAL &hal=AP_HAL::get_HAL();
int main(int argc,char **argv) {
 if(argc!=2) return 1;
 const char *s=argv[1];
 if(!strcmp(s,"i2c_nack")) {
  Slave slave; I2C_TypeDef regs; slave.regs=&regs; slave.reset(33);
  regs.TXDR=123; regs.ISR=I2C_ISR_TXIS|I2C_ISR_NACKF|I2C_ISR_STOPF;
  slave.irq();
  if(slave.transmitted || regs.TXDR!=123 || !(regs.ISR&I2C_ISR_TXE)) return 2;
 } else if(!strcmp(s,"i2c_read")) {
  Slave slave; I2C_TypeDef regs; slave.regs=&regs; slave.reset(33);
  regs.ISR=I2C_ISR_ADDR|I2C_ISR_DIR|I2C_ISR_TXIS; slave.irq();
  if(regs.TXDR!=0xa5 || slave.addressed!=1 || slave.transmitted!=1) return 3;
  regs.ISR=I2C_ISR_RXNE; regs.RXDR=16; slave.expect_index=true; slave.irq();
  for(unsigned i=0;i<4;i++) { regs.RXDR=(33>>(8*i))&255; regs.ISR=I2C_ISR_RXNE; slave.irq(); }
  if(bench::get32(const_cast<const uint8_t *>(slave.memory+16))!=33) return 4;
 } else if(!strcmp(s,"pwm")) {
  PwmInput input; if(!input.start(1)) return 5;
  for(unsigned i=0;i<9;i++) { input.edge(50,true,1000+i*20000); input.edge(50,false,2500+i*20000); }
  if(input.pulses!=9 || input.periods!=8 || input.min_width!=1500 || input.max_period!=20000) return 6;
 } else if(!strcmp(s,"ppm")) {
  bench_ppm_start(33); unsigned sum=0;
  for(unsigned i=0;i<18;i++) { sum+=ppm_segments[i]; fake_irq_tim2(); }
  if(sum!=20000 || bench_ppm_frames()!=1 || !bench_ppm_running()) return 7;
  bench_ppm_stop(); if(bench_ppm_running() || TIM2->CR1 || palReadPad(GPIOB,3)) return 8;
 } else return 9;
}
