"""Local-only low-VRAM candidate renderer. Invoked only by opted-in laptop worker."""
import hashlib,io,json,re,time,zipfile
from pathlib import Path

def render(request_path, output, refs_root):
    from PIL import Image
    import torch
    from diffusers import StableDiffusionXLPipeline,EulerAncestralDiscreteScheduler
    from diffusers.image_processor import IPAdapterMaskProcessor
    from huggingface_hub import snapshot_download
    request=json.loads(request_path.read_text(encoding='utf-8')); model=request['model']
    if request.get('execution')!='local_rtx3050' or len(request['scenes'])!=1 or not all(re.fullmatch('[0-9a-f]{40}',model[k]) for k in ('base_revision','adapter_revision')):raise RuntimeError('Invalid local visual request')
    if not torch.cuda.is_available() or 'RTX 3050' not in torch.cuda.get_device_name(0) or torch.cuda.get_device_properties(0).total_memory<5500*1024**2 or torch.cuda.mem_get_info(0)[0]<4200*1024**2:raise RuntimeError('Local RTX3050 VRAM unavailable')
    started=time.monotonic()
    base=snapshot_download('cagliostrolab/animagine-xl-4.0',revision=model['base_revision'],allow_patterns=['model_index.json','scheduler/*','text_encoder/*','text_encoder_2/*','tokenizer/*','tokenizer_2/*','unet/*','vae/*'],ignore_patterns=['*.bin','*.ckpt'],token=False,local_dir=refs_root.parent/'models'/'base')
    adapter=snapshot_download('h94/IP-Adapter',revision=model['adapter_revision'],allow_patterns=['sdxl_models/ip-adapter_sdxl.safetensors','sdxl_models/image_encoder/config.json','sdxl_models/image_encoder/model.safetensors'],token=False,local_dir=refs_root.parent/'models'/'adapter')
    pipe=StableDiffusionXLPipeline.from_pretrained(base,torch_dtype=torch.float16,use_safetensors=True,local_files_only=True)
    pipe.scheduler=EulerAncestralDiscreteScheduler.from_config(pipe.scheduler.config)
    pipe.load_ip_adapter(adapter,subfolder='sdxl_models',weight_name='ip-adapter_sdxl.safetensors',image_encoder_folder='sdxl_models/image_encoder',local_files_only=True)
    pipe.enable_sequential_cpu_offload();pipe.enable_vae_slicing();pipe.enable_vae_tiling()
    prep=time.monotonic()-started;scene=request['scenes'][0];refs=[];masks=[];w,h=768,448
    for item in scene['characters']:
        name=item['id']
        if not re.fullmatch('[a-z0-9_-]{1,48}',name):raise RuntimeError('Invalid local reference')
        with Image.open(refs_root/(name+'.png')) as im:refs.append(im.convert('RGB'))
        x0,y0,x1,y1=item['region'];mask=Image.new('L',(w,h),0);mask.paste(255,(int(x0*w),int(y0*h),int(x1*w),int(y1*h)));masks.append(mask)
    if refs:
        pipe.set_ip_adapter_scale([[0.55]*len(refs)]);kw={'ip_adapter_image':[refs],'cross_attention_kwargs':{'ip_adapter_masks':[IPAdapterMaskProcessor().preprocess(masks,height=h,width=w).reshape(1,len(refs),h,w)]}}
    else:
        pipe.set_ip_adapter_scale(0.0);kw={'ip_adapter_image':Image.new('RGB',(224,224))}
    t=time.monotonic();pic=pipe(prompt=scene['prompt'],negative_prompt=scene['negative'],width=w,height=h,num_inference_steps=25,guidance_scale=5.0,generator=torch.Generator(device='cpu').manual_seed(scene['seed']),**kw).images[0];elapsed=time.monotonic()-t
    buf=io.BytesIO();pic.save(buf,format='WEBP',quality=94);data=buf.getvalue();name=scene['id']+'.webp'
    with zipfile.ZipFile(output,'x',compression=zipfile.ZIP_STORED) as z:
        z.writestr(name,data);z.writestr('receipt.json',json.dumps({'request_sha256':hashlib.sha256(json.dumps(request,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest(),'gpu':'RTX3050-local','images':{name:hashlib.sha256(data).hexdigest()},'prep_seconds':prep,'inference_seconds':[elapsed]}))

if __name__=='__main__':
    import sys
    render(*(Path(x) for x in sys.argv[1:4]))
