// Synthetic data only. The caller must supply the exact layout in native.py.
template <typename Bias, int R>
void eval_gdn(P p, cudaStream_t stream, int n, void** args) {
    const dim3 grid(128/(8*R), n*16);
    gdn_verify<float,Bias,8,R,true,8,true,true><<<grid,256,0,stream>>>(
        p, (float*)args[3], (Bias*)args[4]);
}
extern "C" int run_gdn(int n, int bias_fp32, cudaStream_t stream, void** args) {
    P p{};
    p.qkv=(half*)args[0]; p.a=(half*)args[1]; p.b=(half*)args[2];
    p.state=(float*)args[5]; p.o=(half*)args[6]; p.cu=(int*)args[7];
    p.idx=(int*)args[8]; p.s_state=262144; p.num_slots=2*n; p.s_idx=1;
    p.qkv_stride=6176; p.H=8; p.HV=16; p.lda=6176; p.ldb=6176;
    p.scale=float(1.0/std::sqrt(128.0));
    p.rbuf=(float*)args[9]; p.rn=(int*)args[10]; p.nmax=n;
    p.rmap=(int*)args[11]; p.ckt=(int*)args[12]; p.cks=(int*)args[13];
    p.z=(half*)args[14]; p.z_row_stride=6176; p.norm_w=args[15]; p.norm_eps=1.e-6f;
    p.conv_state=(half*)args[16]; p.conv_w=(half*)args[17]; p.conv_acc=(int*)args[18];
    p.conv_state_len=10; p.conv_w_rs=4; p.conv_w_cs=1;
    p.conv_st_seq_s=40960; p.conv_st_dim_s=10; p.conv_st_tok_s=1;
    p.hv_shift=4; p.gqa_shift=1;
    if (bias_fp32) {
        if(n==1) eval_gdn<float,2>(p,stream,n,args);
        else eval_gdn<float,4>(p,stream,n,args);
    } else {
        if(n==1) eval_gdn<half,2>(p,stream,n,args);
        else eval_gdn<half,4>(p,stream,n,args);
    }
    return (int)cudaGetLastError();
}
