#include <cuda_runtime.h>

// One-way independent stores. No peer polling, reduction or cross-rank barriers.
__global__ void push(const int4* src, int4* dst, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) dst[i] = src[i];
}
extern "C" int send_rows(int4* dst, const int4* src, int bytes, cudaStream_t stream) {
    if (bytes <= 0 || bytes % 16) return cudaErrorInvalidValue;
    int n = bytes / 16;
    push<<<(n+127)/128,128,0,stream>>>(src,dst,n);
    return cudaGetLastError();
}
