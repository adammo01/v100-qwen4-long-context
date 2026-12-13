  // Observatory: presentation-only controls; existing power authorization stays intact.
  var latestFrame = null, chartPaused = false, visiblePoints = 120, toastTimer;
  var observed = {}, previousState = null, sampleTimes = [], sessionEnergyWh = 0, energyLast = null;
  hist.kv = []; hist.t0 = []; hist.t1 = [];
  function notify(message){
    setTxt('toast', message); $('toast').classList.add('show');
    clearTimeout(toastTimer); toastTimer = setTimeout(function(){$('toast').classList.remove('show');},3000);
  }
  function eventNote(message, level){
    var list = $('activityList');
    if(list.dataset.empty){list.textContent='';delete list.dataset.empty;}
    var item=document.createElement('li'), clock=document.createElement('time'), dot=document.createElement('i'), text=document.createElement('span');
    item.className=level||'';clock.textContent=new Date().toLocaleTimeString('zh-CN',{hour12:false});text.textContent=message;
    item.append(clock,dot,text);list.prepend(item);while(list.children.length>20) list.lastElementChild.remove();
  }
  function stateChange(key,value,message,level){
    if(observed[key]!==value){
      if(observed[key]!==undefined || value) eventNote(message,level);
      observed[key]=value;
    }
  }
  function healthRow(id,label,value,level){
    var row=$(id);row.className='health-item '+(level||'');row.querySelector('b').textContent=label;row.querySelector('span').textContent=value;
  }
  function updateOverview(f){
    latestFrame=f;
    var eng=f.engine||{}, gs=f.gpus||[], now=Date.now();
    var hasEngine=!!eng.kind, active=Number(eng.active)||0, waiting=Number(eng.waiting)||0;
    var max=Number(eng.ctx)||0, kv=Number.isFinite(eng.kv)?eng.kv:null;
    setTxt('contextLimit', max ? (max/1024).toLocaleString('zh-CN',{maximumFractionDigits:1}) : '—');
    setTxt('contextExact', max ? max.toLocaleString('zh-CN')+' tokens · 输入 + 输出合计' : '等待服务报告上限');
    setTxt('modelName',eng.model||'模型信息暂不可用');
    setTxt('poolRatio',kv===null?'—':kv.toFixed(1)+'%');
    setTxt('poolUsed',eng.kv_tok==null?'—':eng.kv_tok.toLocaleString('zh-CN'));
    setTxt('poolCap',eng.kv_cap==null?'—':eng.kv_cap.toLocaleString('zh-CN'));
    $('kvRing').style.strokeDashoffset=kv===null?327:327*(1-Math.min(100,Math.max(0,kv))/100);
    $('kvRing').style.stroke=kv>90?'var(--warn)':'var(--g0)';
    var phase=!hasEngine?'服务待就绪':waiting?'有请求排队':active?'正在处理请求':'服务就绪 · 当前空闲';
    setTxt('systemState',phase);$('systemState').className='status-pill '+(!hasEngine?'bad':waiting?'warning':'');
    setTxt('queueNow',active+' 活跃 / '+waiting+' 排队');
    setTxt('cacheNow',eng.cache_hit==null?'—':eng.cache_hit.toFixed(1)+'%');
    setTxt('recentLatency',eng.recent&&eng.recent.ttft_ms!=null?fmt(eng.recent.ttft_ms,0)+' ms':'暂无近期样本');
    var power=gs.reduce(function(total,g){return total+(Number(g.pw)||0);},0);
    setTxt('totalPower',gs.length?power.toFixed(1)+' W':'—');
    if(energyLast && now-energyLast<5000) sessionEnergyWh+=power*(now-energyLast)/3600000;
    energyLast=now;setTxt('sessionEnergy',sessionEnergyWh.toFixed(2)+' Wh');
    var hottest=gs.length?Math.max.apply(null,gs.map(function(g){return Number(g.t)||0;})):null;
    healthRow('healthService',hasEngine?'推理引擎在线':'推理引擎未就绪',hasEngine?eng.kind+' · :'+eng.port:'等待采集',hasEngine?'':'bad');
    healthRow('healthTemp','GPU 最高温度',hottest===null?'暂无数据':hottest+' °C',hottest>=80?'bad':hottest>=70?'warn':'');
    var disk=f.disk||{};healthRow('healthDisk','系统盘空间',disk.free==null?'暂无数据':disk.free.toFixed(1)+' GB 可用',disk.pct>=95?'bad':disk.pct>=85?'warn':'');
    healthRow('healthQueue','请求队列',waiting?waiting+' 条等待':'无排队',waiting?'warn':'');
    var addr=(f.ip&&/^\d{1,3}(\.\d{1,3}){3}$/.test(f.ip)?f.ip:location.hostname);
    setTxt('apiEndpoint',hasEngine?'http://'+addr+':'+eng.port+'/v1':'等待 API 地址');
    stateChange('engine',hasEngine,hasEngine?'推理服务在线':'推理服务暂不可用',hasEngine?'':'bad');
    var state=active?(eng.prefill>eng.decode&&eng.prefill>5?'prefill':'decode'):'idle';
    if(previousState!==null && previousState!==state) eventNote(state==='idle'?'引擎进入空闲，缓存可继续保留':state==='prefill'?'开始处理输入上下文':'进入输出生成阶段');
    previousState=state;
    stateChange('queue',waiting>0,waiting?'请求进入等待队列':'等待队列已清空',waiting?'warn':'');
    stateChange('hot',hottest!==null&&hottest>=70,hottest>=70?'GPU 温度达到 70°C，请关注散热':'GPU 温度已回落');
    stateChange('disk',disk.pct>=85,disk.pct>=85?'系统盘使用率超过 85%':'系统盘空间恢复','warn');
    hist.kv.push(kv);hist.t0.push(gs[0]?gs[0].t:null);hist.t1.push(gs[1]?gs[1].t:null);sampleTimes.push(now);
    ['kv','t0','t1'].forEach(function(k){if(hist[k].length>MAXPTS) hist[k].shift();});if(sampleTimes.length>MAXPTS) sampleTimes.shift();
    setTxt('rangeNote','本页已采集 '+sampleTimes.length+' 帧 · 最多保留 15 分钟');
    $('sRun').title='引擎当前报告的活跃请求数；不是允许并发的上限';
  }
  var baseRedraw=redraw;
  redraw=function(){
    if(chartPaused) return;
    var originals={};Object.keys(hist).forEach(function(k){originals[k]=hist[k];hist[k]=hist[k].slice(-visiblePoints);});
    var saved=MAXPTS;MAXPTS=visiblePoints;
    baseRedraw();
    drawChart($('cvKv'),[{data:hist.kv,color:'#56d8ed',fill:'rgba(86,216,237,.14)'}],100,'%');
    drawChart($('cvTemp'),[{data:hist.t0,color:'#56d8ed'},{data:hist.t1,color:'#9d9cff'}],100,'°C');
    Object.keys(originals).forEach(function(k){hist[k]=originals[k];});MAXPTS=saved;
  };
  ['cvPower','cvSpeed','cvKv','cvTemp'].forEach(function(id){
    $(id).addEventListener('mousemove',function(ev){
      if(chartPaused) return;
      var box=this.getBoundingClientRect(), n=Math.min(sampleTimes.length,visiblePoints);
      if(!n) return;
      var ratio=Math.max(0,Math.min(1,(ev.clientX-box.left)/(box.width-40)));
      var ago=Math.round((1-ratio)*(visiblePoints-1)), idx=sampleTimes.length-1-ago;
      if(idx<0){setTxt(id+'Readout','该时刻尚未采集数据');return;}
      var keys=id==='cvPower'?['g0','g1']:id==='cvTemp'?['t0','t1']:id==='cvKv'?['kv']:['dec'];
      var unit=id==='cvPower'?' W':id==='cvTemp'?' °C':id==='cvKv'?' %':' tok/s';
      setTxt(id+'Readout',new Date(sampleTimes[idx]).toLocaleTimeString('zh-CN',{hour12:false})+' · '+keys.map(function(k){return fmt(hist[k][idx],1)+unit;}).join(' / '));
    });
    $(id).addEventListener('mouseleave',function(){setTxt(id+'Readout','悬停查看采样读数');});
  });
  document.querySelectorAll('[data-range]').forEach(function(btn){btn.addEventListener('click',function(){
    visiblePoints=Number(this.dataset.range);document.querySelectorAll('[data-range]').forEach(function(b){b.setAttribute('aria-pressed',String(b===btn));});
    if(chartPaused){chartPaused=false;setTxt('pauseCharts','暂停曲线');$('pauseCharts').setAttribute('aria-pressed','false');}redraw();
  });});
  $('pauseCharts').addEventListener('click',function(){chartPaused=!chartPaused;this.textContent=chartPaused?'继续曲线':'暂停曲线';this.setAttribute('aria-pressed',String(chartPaused));notify(chartPaused?'曲线已暂停，实时数值和后台采样继续更新':'曲线已恢复');if(!chartPaused) redraw();});
  $('focusMode').addEventListener('click',function(){var on=document.body.classList.toggle('focus-mode');this.setAttribute('aria-pressed',String(on));this.textContent=on?'退出专注':'专注模式';redraw();});
  $('fullScreen').addEventListener('click',function(){
    var op=document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen();if(op&&op.catch) op.catch(function(){notify('当前浏览器未允许全屏');});
  });
  $('copyApi').addEventListener('click',function(){
    var text=$('apiEndpoint').textContent;if(!latestFrame||!latestFrame.engine){notify('尚未获取 API 地址');return;}
    function fallback(){var el=document.createElement('textarea');el.value=text;el.style.position='fixed';el.style.opacity='0';document.body.append(el);el.select();var ok=document.execCommand('copy');el.remove();notify(ok?'已复制 OpenAI 兼容 API 地址':'复制未成功，请在健康概览中选择地址复制');}
    if(navigator.clipboard&&window.isSecureContext) navigator.clipboard.writeText(text).then(function(){notify('已复制 OpenAI 兼容 API 地址');}).catch(fallback);else fallback();
  });
  $('exportSnapshot').addEventListener('click',function(){
    if(!latestFrame){notify('等待首帧数据后再导出');return;}
    // Export only telemetry, never /api/power tokens or credentials.
    var doc={exported_at:new Date().toISOString(),sample:latestFrame,notes:{context:'engine.ctx 是单请求输入+输出上限',kv_pool:'engine.kv_cap 是缓存池容量，不是单请求上限',energy:'仅本页观测到的 GPU 功耗积分，不含整机功耗'}};
    var url=URL.createObjectURL(new Blob([JSON.stringify(doc,null,2)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download='v100-snapshot-'+Date.now()+'.json';a.click();setTimeout(function(){URL.revokeObjectURL(url);},1000);notify('监控快照已导出');
  });
  document.querySelectorAll('[data-watts]').forEach(function(btn){btn.addEventListener('click',function(){
    if($('powerWatts').disabled){notify('当前连接只允许查看功耗');return;} $('powerWatts').value=this.dataset.watts;$('powerWatts').focus();notify('已填入 '+this.dataset.watts+' W，点击应用后才会生效');
  });});
