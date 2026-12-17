import hashlib,json,pathlib,subprocess,secrets,time,os
r=pathlib.Path.cwd()
status=r/'evidence/mysql-setup.json'
name='grafana-wasm-mysql-20261217'
image_ref='mysql@sha256:2eefa37102820b382a2655dd5f0d3c237dc9e7101881cf8606f0552b134676ac'
try:
 p=subprocess.run(['docker','container','inspect',name],capture_output=True,text=True)
 if p.returncode==0: raise RuntimeError('Container already exists; inspect first')
 p=subprocess.run(['timeout','450','docker','pull',image_ref],capture_output=True,text=True)
 if p.returncode: raise RuntimeError('Image pull failed: '+p.stderr[-1200:])
 auth={'MYSQL_ROOT_PASSWORD':secrets.token_urlsafe(32),'MYSQL_DATABASE':'grafana_test','MYSQL_USER':'grafana','MYSQL_PASSWORD':secrets.token_urlsafe(32)}
 path=r/'mysql-test.env'
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
 with os.fdopen(fd,'w') as f: f.write(''.join(k+'='+v+'\n' for k,v in auth.items()))
 p=subprocess.run(['docker','run','-d','--name',name,'--label','openclaw.task=grafana-wasmer-20261216','--cpus','1','--memory','1g','--pids-limit','256','--env-file',str(path),'-p','127.0.0.1:13306:3306','--mount','type=volume,src=grafana-wasm-mysql-20261217,dst=/var/lib/mysql',image_ref,'--max-connections=30'],capture_output=True,text=True)
 if p.returncode: raise RuntimeError('Container creation failed: '+p.stderr[-1000:])
 for i in range(90):
  p=subprocess.run(['docker','exec',name,'mysqladmin','--protocol=tcp','--host=127.0.0.1','ping','--silent'],capture_output=True,text=True)
  if p.returncode==0: break
  time.sleep(2)
 else: raise RuntimeError('Database not ready within 180 seconds')
 # Grafana 13.4 reads ca_cert_path even when ssl_mode is skip-verify.
 # Export only the fixture's public CA, never its private keys or passwords.
 ca=subprocess.run(['docker','exec',name,'cat','/var/lib/mysql/ca.pem'],capture_output=True,check=True).stdout
 if b'-----BEGIN CERTIFICATE-----' not in ca or b'PRIVATE KEY' in ca:
  raise RuntimeError('Database fixture did not provide a public CA certificate')
 (r/'mysql-ca.pem').write_bytes(ca)
 image=subprocess.run(['docker','image','inspect',image_ref,'--format','{{index .RepoDigests 0}}'],capture_output=True,text=True).stdout.strip()
 status.write_text(json.dumps({'ready':True,'container':name,'image':image,'port':13306,'credential_file':'mysql-test.env','ca_sha256':hashlib.sha256(ca).hexdigest()}))
except Exception as e:
 status.write_text(json.dumps({'ready':False,'error':str(e)}))
 raise
