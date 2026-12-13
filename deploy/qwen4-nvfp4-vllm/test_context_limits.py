"""vLLM 长上下文极限探测
对每个目标 token 数构造【唯一内容】的超长 prompt（避免 prefix cache 命中导致假快），
测量 TTFT / prompt_tokens / 总耗时 / 尾部采样到的 GPU 峰值显存。
用法: python3 test_context_limits.py 65536 131072 262144 ...
"""
import json, sys, time, threading, urllib.request, random, os

BASE = os.environ.get("BASE", "http://127.0.0.1:8084")
MODEL = os.environ.get("MODEL", "Qwen4-35B-A3B-NVFP4")
MAXTOK = int(os.environ.get("MAXTOK", "16"))

def post(path, payload, timeout=3600):
    req = urllib.request.Request(BASE + path,
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def ntok(text):
    return post("/tokenize", {"model": MODEL, "prompt": text}, 600)["count"]

def gpu_peak():
    out = os.popen("nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits").read()
    return max(int(x) for x in out.split())

def sampler(stop, buf):
    while not stop.is_set():
        buf.append(gpu_peak())
        time.sleep(0.25)

CHARS = [
    "的一是不了在人有我他这个们中来上大为和国地到以说时要就出会可也你对生能而",
    "子那得于着下自之年过发后作里用道行所然家种事成方多经么去法学如都同现当没",
    "动面起看定天分还进好小部其些主样理心她本前开但因只从想实日军者意无力它",
    "与长把机十民第公此已工使情明性知全三又关点正业外将两高间由问很最重并物",
    "手应战向头文体政美相见被利什二等产或新己制身果加西斯月话合回特代内信表",
    "化老给世位次度门任常先海通教儿原东声提立及比员解水名真论处走义各入几口",
    "认条平系气题活尔更别打女变四神总何电数安少报才结反受目太量再感建务做接",
    "必场件计管期市直德资命山金指克许统区保至队形社便空决治展马科司五基眼书",
    "非则听白却界达光放强即像难且权思王象完设式色路记南品住告类求据程北边死",
    "张该交规万取拉格望觉术领共确传师观清今切院让识候带导争运笑飞风步改收根",
    "干造言联持组每济车亲极林服快办议往元英士证近失转夫令准布始怎呢存未远叫",
    "台单影具罗字爱击流备兵连调深商算质团集百需价花党华城石级整府离况亚请技",
    "际约示复病息究线似官火断精满支视消越器容照须九增研写称企八功吗包片史委",
    "乎查轻易早曾除农找装广显吧阿李标谈吃图念六引历首医局突专费号尽另周较注",
    "语仅考落青随选列武红响虽推势参希古众构房半节土投某案黑维革划敌致陈律足",
    "态护七兴派孩验责营星够章音跟志底站严巴例防族供效续施留讲型料终答紧黄绝",
    "奇察母京段依批群项故按河米围江织害斗双境客纪采举雪藏网佛切维",
]
BASE_CHARS = "".join(CHARS)


def chunk(nseg, seed):
    """nseg 段，每段 200 个随机汉字 + 唯一段号（块哈希不重复）"""
    r = random.Random(seed)
    parts = []
    for i in range(nseg):
        parts.append("[段%05d]" % i)
        parts.append("".join(r.choice(BASE_CHARS) for _ in range(200)))
        parts.append("\n")
    return "".join(parts)


def build(target, seed=2):
    """生成 token 数≈target 的唯一文本"""
    head = "下面是一段长篇技术文档，请阅读后在最后回答问题。\n\n"
    tail = "\n\n问题：请用 200 字左右总结这份文档的主题、段落结构与编号规律。\n\n回答："
    # 用 100 段（约2万字）估算每段 token 数
    probe = head + chunk(100, seed) + tail
    per_seg = (ntok(probe) - ntok(head + tail)) / 100.0
    nseg = max(1, int(round(target / per_seg)))
    text = head + chunk(nseg, seed) + tail
    for _ in range(8):
        c = ntok(text)
        if abs(c - target) / target <= 0.015:
            break
        nseg = max(1, int(round(nseg * target / c)))
        text = head + chunk(nseg, seed + (nseg % 7)) + tail
    return text, ntok(text)


def run(target):
    text, real = build(target)
    body = {"model": MODEL, "prompt": text, "max_tokens": MAXTOK, "temperature": 0.0,
            "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(BASE + "/v1/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    stop = threading.Event(); buf = []
    th = threading.Thread(target=sampler, args=(stop, buf), daemon=True); th.start()
    t0 = time.perf_counter(); ttft = None; usage = None; err = None
    try:
        with urllib.request.urlopen(req, timeout=7200) as r:
            for raw in r:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                d = line[5:].strip()
                if d == "[DONE]":
                    break
                try:
                    j = json.loads(d)
                except Exception:
                    continue
                if j.get("usage"):
                    usage = j["usage"]
                ch = j.get("choices") or []
                if ch and (ch[0].get("text") or ""):
                    if ttft is None:
                        ttft = time.perf_counter() - t0
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, str(e)[:300])
    total = time.perf_counter() - t0
    stop.set(); th.join(timeout=2)
    peak = max(buf) if buf else 0
    res = dict(target=target, real_tokens=real,
               ttft=(round(ttft, 2) if ttft else None),
               total=round(total, 1),
               prompt_tokens=(usage or {}).get("prompt_tokens"),
               completion_tokens=(usage or {}).get("completion_tokens"),
               prefill_tps=(round(real / ttft, 0) if ttft else None),
               gpu_peak_mib=peak, err=err)
    print(json.dumps(res, ensure_ascii=False), flush=True)
    return res


if __name__ == "__main__":
    targets = [int(x) for x in sys.argv[1:]] or [65536, 131072, 262144]
    out = []
    for t in targets:
        print("=== target %d ===" % t, flush=True)
        out.append(run(t))
    print(json.dumps(out, ensure_ascii=False, indent=1))
