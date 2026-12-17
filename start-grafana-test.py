import pathlib,subprocess,json,time,os,secrets,sys
r=pathlib.Path(os.environ.get('GRAFANA_PORT_ROOT','/data/home/projects/grafana-wasmer-20261216')).resolve()
config=r/'test-config'
auth=json.loads((config/'auth.json').read_text())
for name,value in [('mysql-password',auth['MYSQL_PASSWORD']),('admin-password',secrets.token_urlsafe(32)),('secret-key',secrets.token_urlsafe(48))]:
 p=config/name
 if not p.exists():
  fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
  with os.fdopen(fd,'w') as f:f.write(value)
(config/'grafana.ini').write_text((r/'grafana-test.ini').read_text())
for name in ('run-data','run-logs','test-tmp'):(r/name).mkdir(exist_ok=True)
jobfile=r/'grafana-test-job.json'
if jobfile.exists():
 job=json.loads(jobfile.read_text());pid=job['pid']
 try:os.kill(pid,0)
 except ProcessLookupError:pass
 else:raise RuntimeError('Test process exists; inspect before starting another')
engine=sys.argv[1] if len(sys.argv)>1 else 'v8'
if engine not in ('v8','singlepass','cranelift'):raise ValueError('Unsupported compiler')
module=os.environ.get('GRAFANA_WASM_MODULE',str(r/'evidence/grafana-network.wasm'))
# Keep timeout and Wasmer in the wrapper's process group so stop_server kills
# the actual server too; otherwise timeout creates an orphaned process group.
args=['timeout','--foreground','--kill-after=10','900',str(r/'tools/wasmer/bin/wasmer'),'run','--'+engine,'--compiler-threads','2',module,'--net',
 '--volume',str(r/'runtime-home')+':/grafana','--volume',str(config)+':/test',
 '--volume',str(r/'run-data')+':/var/lib/grafana','--volume',str(r/'run-logs')+':/var/log/grafana',
 '--volume',str(r/'test-tmp')+':/tmp','--volume','/etc/ssl/certs:/etc/ssl/certs',
 '--env','SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt','--env','HOME=/var/lib/grafana','--env','GOMEMLIMIT=1GiB',
 '--env','GRAFANA_WASM_DIAGNOSTICS=1',
 '--','server','--homepath=/grafana','--config=/test/grafana.ini']
log=r/'evidence/grafana-runtime.log'
if log.exists():log.rename(log.with_name('grafana-runtime-'+str(int(time.time()))+'.log'))
runner='import subprocess,json,pathlib,sys; result=subprocess.run(json.loads(sys.argv[1])); pathlib.Path(sys.argv[2]).write_text(json.dumps({"exit_code":result.returncode})+chr(10))'
with log.open('w') as f:
 p=subprocess.Popen([sys.executable,'-c',runner,json.dumps(args),str(r/'evidence/grafana-runtime-exit.json')],stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
jobfile.write_text(json.dumps({'pid':p.pid,'engine':engine,'started_at':time.time(),'timeout_seconds':900}))
print('Started bounded Wasm Grafana runtime; authentication material stays in private test files')
