import {pathToFileURL} from "node:url";
import {execFileSync} from "node:child_process";
import {join} from "node:path";
import assert from "node:assert/strict";
const lib=join(process.env.APPDATA,"npm/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai/dsh-mcp-client/lib/index.js");
const {Config,apply}=await import(pathToFileURL(lib));
for (const profile of ["desktop","web"]) {
  const src = 'from deploy import HOME, PATHS, yaml, json; print(json.dumps(next(i["config"] for x in yaml.safe_load((HOME/PATHS["'+profile+'"]).read_text("utf-8-sig")) for i in x.get("insert",[]) if i.get("id")=="mcp-fastsh")))';
  const cfg=Config(JSON.parse(execFileSync("python",["-B","-c",src],{encoding:"utf8"})));
  const cleanup=[], tools=[];
  const ctx={root:{},logger:console, get(){},tools:{register(t){tools.push(t);return ()=>{};}},effect(f){cleanup.push(f());}};
  try {
    await apply(ctx,{...cfg,failOnStartupError:true});
    assert.equal(tools.length,1);
    assert.equal(tools[0].name,"mcp__fastsh__read_batch");
    const result=await tools[0].execute({queries:[{file:"reader.py",lines:1},{file:"bench.py",find:"def main("}]},{signal:AbortSignal.timeout(10000)});
    assert.ok(JSON.stringify(result).includes("Small stdio") && JSON.stringify(result).includes("def main("));
    console.log(profile,"DSH plugin read_batch PASS");
  } finally {
    for(const f of cleanup.reverse()) await f?.();
  }
}
