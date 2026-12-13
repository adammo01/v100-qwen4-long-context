"""Native-resolution synthetic image-history boundary probe (no user images)."""
import base64
import io
import json
import time
import urllib.error
import urllib.request
from PIL import Image, ImageDraw


def part(index, size):
    image = Image.new('RGB', size, (240-index*11, 230-index*7, 220-index*5))
    ImageDraw.Draw(image).text((40,40), 'Synthetic test image ' + str(index), fill='black')
    output = io.BytesIO()
    image.save(output, format='PNG')
    return {'type':'image_url','image_url':{'url':'data:image/png;base64,'+
        base64.b64encode(output.getvalue()).decode()}}


def post(images):
    body={'model':'Qwen4-35B-A3B-NVFP4','messages':[{'role':'user','content':[
        {'type':'text','text':'These are synthetic test images. Reply only READY.'}, *images]}],
        'max_tokens':32,'temperature':0,'chat_template_kwargs':{'enable_thinking':False}}
    req=urllib.request.Request('http://192.168.1.53:8084/v1/chat/completions',
        data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=180) as r: return r.status,json.load(r)
    except urllib.error.HTTPError as e:
        return e.code,json.load(e)


def main():
    large=[part(i,(2048,2048)) for i in range(8)]
    accepted=large+[part(8,(640,704))]
    started=time.monotonic()
    status,data=post(accepted)
    assert status==200, (status,data)
    answer=data['choices'][0]['message'].get('content','')
    assert 'READY' in answer, 'Unexpected synthetic probe answer'
    result={'accepted_pixels':8*2048*2048+640*704,'images':9,'status':status,
        'seconds':round(time.monotonic()-started,2),'finish_reason':data['choices'][0]['finish_reason']}
    status,data=post(large+[part(8,(2048,2048))])
    assert status==200 and 'READY' in data['choices'][0]['message'].get('content',''),(status,data)
    result['exact_new_limit_pixels']=9*2048*2048
    result['exact_new_limit_status']=status
    status,data=post(large+[part(8,(2048,2048)),part(9,(2048,2048))])
    assert status==400 and 'budget is 37748736' in data['error']['message'],(status,data)
    result['over_budget_status']=status
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()
