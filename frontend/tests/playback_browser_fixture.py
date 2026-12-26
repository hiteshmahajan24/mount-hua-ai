"""Manual local browser QA harness, synthetic silence only; never contacts production."""
import io,json,time,wave
from pathlib import Path
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from urllib.parse import urlparse
DIST=Path(__file__).resolve().parents[1]/'dist'; VERSION='a'*32
buf=io.BytesIO()
with wave.open(buf,'wb') as w:w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(b'\0\0'*16000*25)
WAV=buf.getvalue()
ROWS=[{'chapter':n,'title':f'Synthetic chapter {n}','version':VERSION,'duration':25,'source_text_authorized':False} for n in (285,286,287)]
INSTRUMENT='''<script>(()=>{const tracked=new Set();document.addEventListener('play',e=>{if(e.target.tagName==='AUDIO')tracked.add(e.target)},true);setInterval(()=>{document.documentElement.dataset.qaNarrators=String([...tracked].filter(x=>!x.paused).length);document.documentElement.dataset.qaDetached=String([...tracked].filter(x=>!x.isConnected&&!x.paused).length);document.documentElement.dataset.qaTracked=String(tracked.size)},100)})()</script>'''
class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*a,**kw):super().__init__(*a,directory=str(DIST),**kw)
    def answer(self,body,mime='application/json',status=200):
        if not isinstance(body,bytes):body=json.dumps(body).encode()
        self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    def do_POST(self):
        if self.path=='/api/progress':self.rfile.read(int(self.headers.get('Content-Length','0')));self.answer({'positions':{},'current':None})
        else:self.answer({},404)
    def do_GET(self):
        path=urlparse(self.path).path
        if path in ('/','/player'):
            html=(DIST/'index.html').read_text(encoding='utf-8').replace('</head>',INSTRUMENT+'</head>');self.answer(html.encode(),'text/html');return
        if path=='/api/catalog':self.answer({'chapters':ROWS,'progress':{'positions':{},'current':None},'csrf':'synthetic'});return
        if path=='/api/source-index':self.answer({'chapters':[]});return
        if path.startswith('/api/window/'):self.answer({'center':int(path.split('/')[-1]),'chapters':[{'chapter':n,'state':'cached_verified'} for n in (285,286,287)],'worker_connected':False});return
        if path.startswith('/media/') and path.endswith('/timestamps.json'):
            time.sleep(.6);self.answer([{'start':0,'end':25,'text':'Synthetic test cue'}]);return
        if path.startswith('/media/') and path.endswith('/audio.mp3'):self.answer(WAV,'audio/wav');return
        if path.startswith('/theme/'):self.send_error(404);return
        return super().do_GET()
if __name__=='__main__':ThreadingHTTPServer(('127.0.0.1',8974),Handler).serve_forever()
