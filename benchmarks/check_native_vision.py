"""Native 2K OCR, >4-image history, two admitted vision streams and limits."""
import os
import base64
import io
import json
import time
import urllib.request
import urllib.error
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

BASE = os.getenv('VLLM_BASE_URL', 'http://127.0.0.1:8084').rstrip('/')
FONT = ImageFont.truetype(os.getenv('VISION_TEST_FONT', '/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf'),20)


def picture(number, width=2560, height=1440):
    image = Image.new('RGB',(width,height),'white')
    draw = ImageDraw.Draw(image)
    expected = {'ALPHA':f'AERO-{7391+number}', 'BETA':f'NOVA-{4826+number}', 'GAMMA':f'LUMA-{1658+number}'}
    draw.text((80,45),f'Operations dashboard / document {number}',font=FONT,fill='black')
    for y in range(100,height-100,60):
        draw.line((40,y,width-40,y),fill='#dddddd')
    for (key,value),(x,y) in zip(expected.items(),[(100,170),(width//2,height//2),(width-600,height-180)]):
        draw.rectangle((x-10,y-8,x+420,y+35),fill='white')
        draw.text((x,y),f'{key}: {value}',font=FONT,fill='black')
    output = io.BytesIO();image.save(output,format='PNG')
    return 'data:image/png;base64,'+base64.b64encode(output.getvalue()).decode(),expected


def call(images, prompt, stream=False, history=False):
    parts=[{'type':'image_url','image_url':{'url':image}} for image in images]+[{'type':'text','text':prompt}]
    data={'model':'Qwen4-35B-A3B-NVFP4','messages':[{'role':'user','content':parts}],
          'max_tokens':2048 if stream else 256,'stream':stream,'temperature':0,
          'chat_template_kwargs':{'enable_thinking':False}}
    if history:
        midpoint=len(images)//2
        data['messages']=[{'role':'user','content':parts[:midpoint]+[{'type':'text','text':'Keep these screenshots as references.'}]},
                          {'role':'assistant','content':'Noted.'},
                          {'role':'user','content':parts[midpoint:]}]
    if stream: data['min_tokens']=2048
    req=urllib.request.Request(BASE+'/v1/chat/completions',data=json.dumps(data).encode(),headers={'Content-Type':'application/json'})
    started=time.monotonic()
    try:
        response=urllib.request.urlopen(req,timeout=300)
        if stream:return response
        result={'status':response.status,'seconds':time.monotonic()-started,'body':json.load(response)}
        response.close();return result
    except urllib.error.HTTPError as exc:
        return {'status':exc.code,'body':json.load(exc)}


def main():
    results={}
    image,expected=picture(0)
    results['native_2k_ocr']=call([image],'Read the exact ALPHA, BETA and GAMMA codes in this screenshot. Return JSON only.')
    assert results['native_2k_ocr']['status']==200,results
    answer=results['native_2k_ocr']['body']['choices'][0]['message']['content']
    assert all(value in answer for value in expected.values()),answer
    images=[picture(i)[0] for i in range(8)]
    results['eight_native_2k']=call(images,'There are eight screenshots in conversation order. Read ALPHA from the first screenshot and GAMMA from the eighth screenshot. Return both exact codes.',history=True)
    assert results['eight_native_2k']['status']==200,results['eight_native_2k']
    answer=results['eight_native_2k']['body']['choices'][0]['message']['content']
    assert 'AERO-7391' in answer and 'LUMA-1665' in answer,answer
    results['33_images']=call([image]*33,'Read these screenshots.')
    assert results['33_images']['status'] in (400,413)
    big,_=picture(0,3000,1600)
    results['oversize']=call([big],'Read this screenshot.')
    assert results['oversize']['status']==400
    results['pixel_sum']=call(images+[image]*2,'Read these screenshots.')
    assert results['pixel_sum']['status']==400
    held=[]
    try:
        for i in range(2):
            response=call([images[i]],'Describe this dashboard in exhaustive detail and list many observations.',True)
            assert not isinstance(response,dict),response
            held.append(response)
            response.readline()
        results['third_vision']=call([images[2]],'Read ALPHA.')
        assert results['third_vision']['status']==429
        results['text_during_two_vision']=call([],'What is 17 times 23? Return only the number.')
        assert results['text_during_two_vision']['status']==200
        assert '391' in results['text_during_two_vision']['body']['choices'][0]['message']['content']
    finally:
        for response in held:response.close()
    time.sleep(2)
    results['after_cancel']=call([image],'Read the ALPHA code.')
    assert results['after_cancel']['status']==200
    with urllib.request.urlopen(BASE+'/health',timeout=10) as response:results['health']=response.status
    Path('native-vision-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
    print(json.dumps({k:v['status'] if isinstance(v,dict) else v for k,v in results.items()}))

if __name__ == "__main__":
    main()
