// 使い方（dev_log 25）：g++ -O2 -o /tmp/t tools/alloc_growth_test.cpp して、/tmp/t（glibc の malloc）と
//   LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libtbbmalloc_proxy.so.2 /tmp/t（nvblox_node と同じ TBB の malloc）を比べる。
//   出力は 1 行に「大きさ [B] 時間 [ms] マイナーページフォールトの数」。
// 少しずつ大きくなるメッセージ（std::vector<uint8_t>）を毎回作って捨てる。1 回の時間とマイナーページフォールトの数を出す
#include <vector>
#include <cstdio>
#include <cstring>
#include <chrono>
#include <sys/resource.h>
static long faults(){ rusage u; getrusage(RUSAGE_SELF,&u); return u.ru_minflt; }
int main(){
  std::vector<unsigned char> src(16<<20, 1);
  for (size_t n = 6000000; n < 11000000; n += 25000) {   // 25 KB ずつ増やす（約 1,500 点 × 16 B）
    long f0 = faults(); auto t0 = std::chrono::steady_clock::now();
    { std::vector<unsigned char> msg; msg.resize(n); std::memcpy(msg.data(), src.data(), n); asm volatile("" ::: "memory"); }
    auto t1 = std::chrono::steady_clock::now();
    printf("%zu %.3f %ld\n", n, std::chrono::duration<double,std::milli>(t1-t0).count(), faults()-f0);
  }
}
