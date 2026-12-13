// Address-dependent full-allocation patterns plus a separately timed STREAM triad.
#include <cuda_runtime.h>
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <vector>

#define CUDA(x) do { auto e=(x); if(e!=cudaSuccess) { fprintf(stderr,"CUDA: %s at %d\n",cudaGetErrorString(e),__LINE__); exit(2); } } while(0)

__device__ uint64_t pattern(size_t i, unsigned seed) {
    uint64_t x=uint64_t(i)^((uint64_t(seed)+1)*0x9e3779b97f4a7c15ULL);
    x=(x^(x>>30))*0xbf58476d1ce4e5b9ULL;
    x=(x^(x>>27))*0x94d049bb133111ebULL;
    x^=x>>31;
    switch(seed%4) {
        case 0: return x;
        case 1: return ~x;
        case 2: return (i&1)?0xaaaaaaaaaaaaaaaaULL:0x5555555555555555ULL;
        default: return (uint64_t(1)<<(seed%64)) ^ uint64_t(i);
    }
}
__global__ void fill(uint64_t *p,size_t n,unsigned seed) {
    for(size_t i=blockIdx.x*blockDim.x+threadIdx.x;i<n;i+=gridDim.x*blockDim.x) p[i]=pattern(i,seed);
}
__global__ void verify(const uint64_t *p,size_t n,unsigned seed,unsigned long long *errors) {
    unsigned long long count=0;
    for(size_t i=blockIdx.x*blockDim.x+threadIdx.x;i<n;i+=gridDim.x*blockDim.x) count+=(p[i]!=pattern(i,seed));
    if(count) atomicAdd(errors,count);
}
__global__ void triad(float *a,const float *b,const float *c,size_t n) {
    for(size_t i=blockIdx.x*blockDim.x+threadIdx.x;i<n;i+=gridDim.x*blockDim.x) a[i]=b[i]+3.0f*c[i];
}
int main(int argc,char **argv) {
    int device=argc>1?atoi(argv[1]):0;
    int seconds=argc>2?atoi(argv[2]):90;
    CUDA(cudaSetDevice(device));
    size_t free,total; CUDA(cudaMemGetInfo(&free,&total));
    size_t bytes=(free*9/10)&~size_t(255), n=bytes/sizeof(uint64_t);
    uint64_t *p; unsigned long long *errors;
    CUDA(cudaMalloc(&p,bytes)); CUDA(cudaMalloc(&errors,sizeof(*errors)));
    CUDA(cudaMemset(errors,0,sizeof(*errors)));
    auto begin=std::chrono::steady_clock::now(); unsigned seed=0;
    printf("device=%d allocation_bytes=%zu free_bytes=%zu seconds=%d\n",device,bytes,free,seconds); fflush(stdout);
    do {
        fill<<<4096,256>>>(p,n,seed); CUDA(cudaGetLastError());
        verify<<<4096,256>>>(p,n,seed,errors); CUDA(cudaGetLastError());
        CUDA(cudaDeviceSynchronize());
        unsigned long long bad; CUDA(cudaMemcpy(&bad,errors,sizeof(bad),cudaMemcpyDeviceToHost));
        if(bad) { printf("FAIL device=%d seed=%u mismatches=%llu\n",device,seed,bad); return 3; }
        ++seed;
        if(seed%32==0) { printf("verified_patterns=%u\n",seed); fflush(stdout); }
    } while(std::chrono::duration<double>(std::chrono::steady_clock::now()-begin).count()<seconds);
    CUDA(cudaFree(p)); CUDA(cudaFree(errors));
    size_t count=128ULL*1024*1024;
    float *a,*b,*c; CUDA(cudaMalloc(&a,count*4)); CUDA(cudaMalloc(&b,count*4)); CUDA(cudaMalloc(&c,count*4));
    CUDA(cudaMemset(b,0,count*4)); CUDA(cudaMemset(c,0,count*4));
    cudaEvent_t start,end; CUDA(cudaEventCreate(&start)); CUDA(cudaEventCreate(&end));
    std::vector<float> bandwidth;
    for(int rep=0;rep<7;rep++) {
        triad<<<4096,256>>>(a,b,c,count); CUDA(cudaDeviceSynchronize());
        CUDA(cudaEventRecord(start));
        for(int k=0;k<30;k++) triad<<<4096,256>>>(a,b,c,count);
        CUDA(cudaEventRecord(end)); CUDA(cudaEventSynchronize(end));
        float ms; CUDA(cudaEventElapsedTime(&ms,start,end));
        bandwidth.push_back(double(count)*4*3*30/(double(ms)*1e6));
    }
    std::sort(bandwidth.begin(),bandwidth.end());
    printf("PASS device=%d verified_patterns=%u mismatches=0 triad_median_GBps=%.3f\n",device,seed,bandwidth[3]);
    CUDA(cudaFree(a)); CUDA(cudaFree(b)); CUDA(cudaFree(c));
    CUDA(cudaEventDestroy(start)); CUDA(cudaEventDestroy(end));
}
