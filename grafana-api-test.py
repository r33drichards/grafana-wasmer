import pathlib,json,urllib.request,urllib.error,http.cookiejar,sys,os
r=pathlib.Path(os.environ.get('GRAFANA_PORT_ROOT','/data/home/projects/grafana-wasmer-20261216')).resolve()
base='http://127.0.0.1:13000'
password=(r/'test-config/admin-password').read_text()
opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
results={};phase=sys.argv[1] if len(sys.argv)>1 else 'create'

def call(path,body=None,expected=200,opener=opener):
 data=None if body is None else json.dumps(body).encode()
 req=urllib.request.Request(base+path,data=data,headers={'Content-Type':'application/json','Origin':base})
 try:
  with opener.open(req,timeout=20) as response:status,payload=response.status,response.read()
 except urllib.error.HTTPError as error:status,payload=error.code,error.read()
 if status!=expected:
  safe=payload.decode(errors='replace').replace(password,'[REDACTED]')[:1500]
  raise RuntimeError(f'{path}: expected {expected}, got {status}: {safe}')
 return json.loads(payload) if payload else None

try:
 health=call('/api/health');assert health['database']=='ok';results['database_health']=True
 call('/api/user',expected=401);results['anonymous_access_rejected']=True
 if phase=='create':
  call('/login',{'user':'grafana-admin','password':'deliberately-invalid-test-password'},expected=401);results['wrong_password_rejected']=True
 call('/login',{'user':'grafana-admin','password':password});results['login']=True
 profile=call('/api/user');assert profile['login']=='grafana-admin';results['authenticated_profile']=True
 if phase=='create':
  datasource={'uid':'wasmer-smoke-data','name':'Wasmer TestData','type':'grafana-testdata-datasource','access':'proxy','isDefault':True}
  call('/api/datasources',datasource)
  dashboard={'uid':'wasmer-port-smoke','title':'Wasmer persistence proof','schemaVersion':41,'version':0,'panels':[{'id':1,'type':'timeseries','title':'Wasm TestData query','gridPos':{'h':8,'w':12,'x':0,'y':0},'datasource':{'uid':'wasmer-smoke-data','type':'grafana-testdata-datasource'},'targets':[{'refId':'A','scenarioId':'random_walk'}]}]}
  saved=call('/api/dashboards/db',{'dashboard':dashboard,'overwrite':True})
  assert saved.get('status')=='success';results['dashboard_saved']=True
 loaded=call('/api/dashboards/uid/wasmer-port-smoke');assert loaded['dashboard']['title']=='Wasmer persistence proof';results['dashboard_loaded']=True
 datasource=call('/api/datasources/uid/wasmer-smoke-data');assert datasource['type']=='grafana-testdata-datasource';results['datasource_loaded']=True
 query=call('/api/ds/query',{'from':'now-5m','to':'now','queries':[{'refId':'A','datasource':{'uid':'wasmer-smoke-data','type':'grafana-testdata-datasource'},'scenarioId':'random_walk','intervalMs':1000,'maxDataPoints':20}]})
 frames=query['results']['A'].get('frames',[]);assert frames and frames[0].get('data',{}).get('values');results['datasource_query']=True
 results['phase']=phase;results['passed']=True
except Exception as e:
 results.update({'phase':phase,'passed':False,'error':str(e).replace(password,'[REDACTED]')})
(r/f'evidence/grafana-api-{phase}.json').write_text(json.dumps(results,indent=2)+'\n');print(json.dumps(results))
if not results['passed']:raise SystemExit(1)
