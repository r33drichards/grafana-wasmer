import pathlib,json,subprocess,urllib.request,os
r=pathlib.Path(os.environ.get('GRAFANA_PORT_ROOT','/data/home/projects/grafana-wasmer-20261216')).resolve()
secrets=[]
for name in ('admin-password','mysql-password','secret-key'):
 p=r/'test-config'/name
 if p.exists():secrets.append(p.read_text())
def redact(text):
 for secret in secrets:
  if secret:text=text.replace(secret,'[REDACTED]')
 return text
for name in ('evidence/network-build-final.json','evidence/network-build-final.log','network-build-final-console.log'):
 p=r/name
 print(name,redact(p.read_text()[-2500:]) if p.exists() else 'pending')
p=r/'grafana-test-job.json'
if p.exists():
 job=json.loads(p.read_text());print('RUNTIME_PROCESS',subprocess.run(['ps','-p',str(job['pid']),'-o','pid,stat,comm,etime'],capture_output=True,text=True).stdout)
p=r/'evidence/grafana-runtime.log'
if p.exists():print('RUNTIME_LOG',redact(p.read_text(errors='replace')[-12000:]))
try:
 with urllib.request.urlopen('http://127.0.0.1:13000/api/health',timeout=3) as response:print('HEALTH',response.status,response.read(1000).decode())
except Exception as e:print('HEALTH_ERROR',str(e))
