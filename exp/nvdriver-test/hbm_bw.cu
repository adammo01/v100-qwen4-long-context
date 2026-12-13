// HBM2 带宽测量工具 —— A/B 对比锚点
//
// 口径对齐 nvdriver README 的 benchmark 表:
//   - HBM2 D2D Copy : 12 x 256 MiB (read+write 记账)
//   - STREAM Triad  : 768 MiB, 真正的 elementwise (a+b)*c, 2 reads + 1 write = 3*bytes
//
// 用法: ./hbm_bw <device> [iters]
// 输出: 每卡固定行序, 便于改时钟前后 diff

#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <ctime>
#include <cuda_runtime.h>

#define CHECK(x) do { cudaError_t e = (x); if (e != cudaSuccess) { \
    fprintf(stderr, "CUDA err %s @%d: %s\n", #x, __LINE__, cudaGetErrorString(e)); \
    exit(1); } } while (0)

static double now_s() {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

// 真正的 STREAM Triad: a[i] = b[i] + c[i]  (2 reads + 1 write)
__global__ void triad(const float4 *__restrict__ b,
                      const float4 *__restrict__ c,
                      float4 *__restrict__ a, size_t n4) {
    size_t i = (size_t)blockIdx.x * blockDim.x + threadIdx.x;
    size_t stride = (size_t)gridDim.x * blockDim.x;
    for (; i < n4; i += stride) {
        float4 bv = b[i];
        float4 cv = c[i];
        float4 av;
        av.x = bv.x + cv.x;
        av.y = bv.y + cv.y;
        av.z = bv.z + cv.z;
        av.w = bv.w + cv.w;
        a[i] = av;
    }
}

static double bench_triad(cudaStream_t s, size_t bytes, int iters) {
    float4 *a = nullptr, *b = nullptr, *c = nullptr;
    CHECK(cudaMalloc(&a, bytes));
    CHECK(cudaMalloc(&b, bytes));
    CHECK(cudaMalloc(&c, bytes));
    CHECK(cudaMemset(a, 0, bytes));
    CHECK(cudaMemset(b, 1, bytes));
    CHECK(cudaMemset(c, 2, bytes));

    size_t n4 = bytes / sizeof(float4);
    int block = 256;
    int grid = (int)((n4 + block - 1) / block);
    if (grid > 8192) grid = 8192;

    // warmup
    triad<<<grid, block, 0, s>>>(b, c, a, n4);
    CHECK(cudaGetLastError());
    CHECK(cudaStreamSynchronize(s));

    double t0 = now_s();
    for (int i = 0; i < iters; ++i) {
        triad<<<grid, block, 0, s>>>(b, c, a, n4);
    }
    CHECK(cudaGetLastError());
    CHECK(cudaStreamSynchronize(s));
    double t1 = now_s();

    CHECK(cudaFree(a)); CHECK(cudaFree(b)); CHECK(cudaFree(c));
    double sec = t1 - t0;
    return (double)bytes * 3.0 * iters / sec / 1e9; // 2 read + 1 write
}

static double bench_d2d_copy(cudaStream_t s, size_t bytes, int iters) {
    void *a = nullptr, *b = nullptr;
    CHECK(cudaMalloc(&a, bytes));
    CHECK(cudaMalloc(&b, bytes));
    CHECK(cudaMemset(a, 1, bytes));
    CHECK(cudaMemset(b, 2, bytes));

    CHECK(cudaMemcpyAsync(b, a, bytes, cudaMemcpyDeviceToDevice, s));
    CHECK(cudaStreamSynchronize(s));

    double t0 = now_s();
    for (int i = 0; i < iters; ++i) {
        CHECK(cudaMemcpyAsync(b, a, bytes, cudaMemcpyDeviceToDevice, s));
    }
    CHECK(cudaStreamSynchronize(s));
    double t1 = now_s();

    CHECK(cudaFree(a)); CHECK(cudaFree(b));
    return (double)bytes * iters / (t1 - t0) / 1e9;
}

int main(int argc, char **argv) {
    int dev = (argc > 1) ? atoi(argv[1]) : 0;
    int iters = (argc > 2) ? atoi(argv[2]) : 12;
    size_t copy_bytes = 256ull * 1024 * 1024;
    size_t triad_bytes = 768ull * 1024 * 1024;

    CHECK(cudaSetDevice(dev));
    cudaDeviceProp prop;
    CHECK(cudaGetDeviceProperties(&prop, dev));

    cudaStream_t s;
    CHECK(cudaStreamCreate(&s));

    size_t free_b = 0, total_b = 0;
    CHECK(cudaMemGetInfo(&free_b, &total_b));

    printf("# device=%d name=%s sm=%d.%d memClkRate=%d kHz busWidth=%d totalMem=%.1f GB freeMem=%.1f GB\n",
           dev, prop.name, prop.major, prop.minor,
           prop.memoryClockRate, prop.memoryBusWidth,
           total_b / 1e9, free_b / 1e9);

    double copy_gbps = bench_d2d_copy(s, copy_bytes, iters);
    double triad_gbps = bench_triad(s, triad_bytes, iters);
    printf("D2D_COPY_256MiB_x%d,%.2f\n", iters, copy_gbps);
    printf("TRIAD_768MiB_x%d,%.2f\n", iters, triad_gbps);

    CHECK(cudaStreamDestroy(s));
    return 0;
}
