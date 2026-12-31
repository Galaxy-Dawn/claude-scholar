'use strict';
const fs=require('node:fs'), path=require('node:path');
const {execFileSync}=require('node:child_process');
const {join}=path;
function npm(args,options) {
  if(process.platform!=='win32')return execFileSync('npm',args,options);
  const dirs=[path.dirname(process.execPath),...(process.env.PATH||'').split(path.delimiter)];
  const cli=dirs.filter(path.isAbsolute).map(d=>join(d,'node_modules/npm/bin/npm-cli.js')).find(f=>fs.existsSync(f));
  if(!cli)throw Error('Install npm with Node.js.');
  return execFileSync(process.execPath,[cli,...args],options);
}
// Only an explicit setup may fetch a release. No host credentials or document URLs.
const limit=16*1024*1024;
class InvalidRelease extends Error {}
const transient=new Set(['ETIMEDOUT','EAI_AGAIN','ECONNRESET','ECONNREFUSED','EPIPE','EHOSTUNREACH',
  'ENETUNREACH','ERR_STREAM_PREMATURE_CLOSE','HTTP 408','HTTP 429','HTTP 500','HTTP 502','HTTP 503','HTTP 504']);

// Use one deadline for redirects, backoff and body reads. Retry only the failed hop.
async function request(url,deadline) {
  const host=url.hostname;
  for(let attempt=1;attempt<=3;attempt++) {
    const remaining=deadline-performance.now();
    if(remaining<1)throw Error(host+' download deadline exceeded');
    const signal=AbortSignal.timeout(Math.min(20000,Math.floor(remaining)));
    let retryAfter,reason;
    try {
      // Allow several DNS addresses within one attempt, with more time on slower networks.
      const options={signal,autoSelectFamily:true,autoSelectFamilyAttemptTimeout:750*attempt};
      const res=await new Promise((resolve,reject)=>require('node:https').get(url,options,resolve).once('error',reject));
      if(res.statusCode===200) {
        const chunks=[];
        let size=0;
        for await (const chunk of res) {
          size+=chunk.length;
          if(size>limit)throw new InvalidRelease('Release asset too large.');
          chunks.push(chunk);
        }
        return Buffer.concat(chunks);
      }
      res.destroy();
      if([301,302,303,307,308].includes(res.statusCode)&&res.headers.location) {
        try {return new URL(res.headers.location,url);}
        catch {throw new InvalidRelease('Unexpected release redirect.');}
      }
      reason='HTTP '+res.statusCode;
      retryAfter=res.headers['retry-after'];
    } catch(err) {
      if(err instanceof InvalidRelease)throw err;
      reason=signal.aborted?'ETIMEDOUT':err.code||'NETWORK_ERROR';
    }
    // Never print a signed asset URL, request headers or a raw transport error.
    const detail=host+' '+reason+' (attempt '+attempt+'/3)';
    if(!transient.has(reason)||attempt===3)throw Error(detail);
    let wait=500*attempt;
    if(retryAfter) {
      const ms=/^\d+$/.test(retryAfter)?Number(retryAfter)*1000:Date.parse(retryAfter)-Date.now();
      if(ms>wait)wait=ms;
    }
    if(wait>=deadline-performance.now())throw Error(detail+' exceeds download deadline');
    console.error(detail+', retrying in '+wait+' ms');
    await require('node:timers/promises').setTimeout(wait);
  }
}
async function download(version) {
  const release='https://github.com/shaoXiang0325/research-ppt/releases/download/v'+version;
  const asset='research-ppt-local-'+version+'.tgz';
  const allowed=new Set(['github.com','release-assets.githubusercontent.com','objects.githubusercontent.com','github-releases.githubusercontent.com']);
  let url=new URL(release+'/'+asset);
  const deadline=performance.now()+60000;
  for(let i=0;i<5;i++) {
    if(url.protocol!=='https:' || url.username || url.password || url.port || !allowed.has(url.hostname))
      throw Error('Unexpected release redirect.');
    const result=await request(url,deadline);
    if(Buffer.isBuffer(result))return result;
    url=result;
  }
  throw Error('Too many release redirects.');
}

// The tar digest survives gzip header changes. Never trust a digest supplied by the input package.
module.exports=async(args,{archive,portable,pkgdir,version})=>{
  const native=args.includes('--native'), mode=native?'native':'basic';
  const offline=args.includes('--offline');
  const paths=args.filter(x=>x!=='--native'&&x!=='--offline');
  const src=paths[0]||archive;
  if(paths.length>1 || !path.isAbsolute(src))throw Error('Usage: --setup [ABSOLUTE_TGZ] [--offline] [--native]');
  const pin=require('./package-pin.json');
  if(pin.version!==version)throw Error('Release and adapter versions differ.');
  const dest=join(portable,mode);
  let bytes;
  if(fs.existsSync(src)) {
    const size=fs.lstatSync(src);
    if(!size.isFile()||size.size>limit)throw Error('Invalid local archive.');
    bytes=fs.readFileSync(src);
  } else if(paths.length||process.env.RESEARCH_PPT_PACKAGE) {
    throw Error('Missing local engine archive. See references/setup.md.');
  } else if(!fs.existsSync(dest)) {
    if(offline)throw Error('Missing local engine archive. See references/setup.md.');
    try {bytes=await download(version);}
    catch(err){throw Error('Engine download failed ('+err.message+'). Use the offline kit in references/setup.md.');}
  }
  if(bytes) {
    const tar=require('node:zlib').gunzipSync(bytes,{maxOutputLength:32*1024*1024});
    if(require('node:crypto').createHash('sha256').update(tar).digest('hex')!==pin.sha256)
      throw Error('Engine archive integrity mismatch.');
  }
  if(fs.existsSync(dest)) {
    if(fs.readFileSync(join(dest,'receipt'),'utf8')!==pin.sha256)throw Error('Existing installation differs.');
    return;
  }
  fs.mkdirSync(portable,{recursive:true});
  const tmp=fs.mkdtempSync(join(portable,'.setup-'));
  try {
    const prefix=join(tmp,mode);
    fs.mkdirSync(prefix);
    const file=join(tmp,'engine.tgz');
    fs.writeFileSync(file,bytes);
    const options={cwd:prefix,encoding:'utf8',timeout:120000,windowsHide:true};
    npm(['install','--prefix',prefix,'--ignore-scripts','--no-audit','--no-fund','--no-bin-links',
         '--no-save','--no-package-lock',...(native?['--include=optional']:['--omit=optional']),
         ...(!native||offline?['--offline']:[]),file],options);
    const dir=pkgdir(tmp,mode);
    const run=(...args)=>execFileSync(process.execPath,[join(dir,'scripts/render.cjs'),...args],options);
    const doctor=JSON.parse(run('--doctor'));
    if(doctor.engine!==version||doctor.missingDependencies.length)throw Error('Engine check failed.');
    if(native&&!doctor.optional.equations)throw Error('Canvas unavailable. Check npm access or use offline setup.');
    run(join(dir,'references/outline.md'),join(tmp,'sample.pptx'),'--slides','5');
    if(!fs.statSync(join(tmp,'sample.pptx')).size)throw Error('Empty trial export.');
    fs.writeFileSync(join(prefix,'receipt'),pin.sha256);
    fs.renameSync(prefix,dest);
  } finally {fs.rmSync(tmp,{recursive:true,force:true});}
};
