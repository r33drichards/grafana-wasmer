import urllib.request,pathlib,hashlib,tarfile,json,os
r=pathlib.Path(os.environ.get('GRAFANA_PORT_ROOT','/data/home/projects/grafana-wasmer-20261216')).resolve()
p=pathlib.Path('/tmp/grafana-13.4.0-assets.tar.gz')
url='https://dl.grafana.com/grafana/release/13.4.0/grafana_13.4.0_47910217634_linux_amd64.tar.gz'
expected='536489fe267a1679697abd4b389223e0ed3a58a94837590ca4cf422ffe8c8d23'
h=hashlib.sha256()
with urllib.request.urlopen(url,timeout=30) as src,p.open('wb') as dst:
 while chunk:=src.read(1024*1024):h.update(chunk);dst.write(chunk)
assert h.hexdigest()==expected,'Archive checksum mismatch'
dest=r/'runtime-home';dest.mkdir(exist_ok=False)
with tarfile.open(p) as t:
 members=[]
 for m in t.getmembers():
  parts=pathlib.PurePosixPath(m.name).parts
  if len(parts)>1 and parts[1] in ('public','conf','LICENSE','NOTICE','VERSION'):
   m.name=str(pathlib.PurePosixPath(*parts[1:]));members.append(m)
 t.extractall(dest,members=members,filter='data')
(r/'evidence/frontend-artifact.json').write_text(json.dumps({'source':url,'sha256':h.hexdigest(),'native_backend_extracted':False}))
p.unlink()
print('Verified and extracted matching frontend assets')
