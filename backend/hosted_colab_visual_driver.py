"""Fixed source driver; private approved scene prompts and original refs only.
No GPU starts merely on import. Pinned model snapshots provided by host.
"""
import hashlib,io,json,time,zipfile
from pathlib import Path
PIPE=None
MODEL=None

def render(request_path,output):
    global PIPE,MODEL
    from PIL import Image
    import torch
    from diffusers import StableDiffusionXLPipeline,EulerAncestralDiscreteScheduler
    from diffusers.image_processor import IPAdapterMaskProcessor
    from huggingface_hub import snapshot_download
    request=json.loads(request_path.read_text());model=request['model']
    gpu=torch.cuda.get_device_name(0)
    if 'T4' not in gpu:raise RuntimeError('Free T4 required')
    start=time.monotonic()
    if PIPE is None:
        base=snapshot_download('cagliostrolab/animagine-xl-4.0',revision=model['base_revision'],allow_patterns=['model_index.json','scheduler/*','text_encoder/*','text_encoder_2/*','tokenizer/*','tokenizer_2/*','unet/*','vae/*'],ignore_patterns=['*.bin','*.ckpt'])
        adapter=snapshot_download('h94/IP-Adapter',revision=model['adapter_revision'],allow_patterns=['sdxl_models/ip-adapter_sdxl.safetensors','sdxl_models/image_encoder/config.json','sdxl_models/image_encoder/model.safetensors'])
        PIPE=StableDiffusionXLPipeline.from_pretrained(base,torch_dtype=torch.float16,use_safetensors=True)
        PIPE.scheduler=EulerAncestralDiscreteScheduler.from_config(PIPE.scheduler.config)
        PIPE.load_ip_adapter(adapter,subfolder='sdxl_models',weight_name='ip-adapter_sdxl.safetensors',image_encoder_folder='sdxl_models/image_encoder')
        PIPE.enable_model_cpu_offload()
        MODEL=model
    if MODEL!=model:raise RuntimeError('Model revision changed')
    prep=time.monotonic()-start
    images={};times=[]
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_STORED) as z:
        for scene in request['scenes']:
            cast=scene['characters'];refs=[];masks=[]
            for item in cast:
                with Image.open('/content/mh_ref_'+item['id']+'.png') as src:refs.append(src.convert('RGB'))
                x0,y0,x1,y1=item['region'];mask=Image.new('L',(1344,768),0);mask.paste(255,(int(x0*1344),int(y0*768),int(x1*1344),int(y1*768)));masks.append(mask)
            kw={}
            if refs:
                PIPE.set_ip_adapter_scale([[0.55]*len(refs)])
                kw={'ip_adapter_image':[refs],'cross_attention_kwargs':{'ip_adapter_masks':[IPAdapterMaskProcessor().preprocess(masks,height=768,width=1344).reshape(1,len(refs),768,1344)]}}
            else:
                PIPE.set_ip_adapter_scale(0.0)
                # Loaded adapter still expects one image input; zero-weight blank reference contributes no identity.
                kw={'ip_adapter_image':Image.new('RGB',(224,224))}
            t=time.monotonic()
            pic=PIPE(prompt=scene['prompt'],negative_prompt=scene['negative'],width=1344,height=768,num_inference_steps=28,guidance_scale=5.0,generator=torch.Generator(device='cpu').manual_seed(scene['seed']),**kw).images[0]
            times.append(time.monotonic()-t)
            f=io.BytesIO();pic.save(f,format='WEBP',quality=94);b=f.getvalue();name=scene['id']+'.webp';images[name]=hashlib.sha256(b).hexdigest();z.writestr(name,b)
        z.writestr('receipt.json',json.dumps({'request_sha256':hashlib.sha256(json.dumps(request,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest(),'gpu':'T4','images':images,'prep_seconds':prep,'inference_seconds':times}))
