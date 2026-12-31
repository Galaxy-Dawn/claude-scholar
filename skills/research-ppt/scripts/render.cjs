#!/usr/bin/env node
'use strict';
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const version = '1.4.2';
const skill = path.dirname(__dirname);
const home = os.homedir();
const base = path.resolve(skill,'../../..');
const local = path.basename(base)==='.gemini' && path.basename(path.resolve(skill,'../..'))==='config'
  ? path.dirname(base) : base;
const portable = path.join(home,'.research-ppt','portable',version);
const archive = process.env.RESEARCH_PPT_PACKAGE || path.join(skill,'assets','research-ppt-local-'+version+'.tgz');
const pkgdir = (dir,mode)=>path.join(dir,mode,'node_modules','research-ppt-local');

function locate() {
  const binding = path.join(skill,'edition');
  const edition = fs.existsSync(binding) ? fs.readFileSync(binding,'utf8').trim() : 'full';
  if (!['basic','full'].includes(edition)) throw Error('Invalid Research PPT edition.');
  const root = dir=>path.join(dir,'.research-ppt','versions',version,edition);
  const override = process.env.RESEARCH_PPT_ENGINE;
  if (override && !path.isAbsolute(override)) throw Error('RESEARCH_PPT_ENGINE must be an absolute directory.');
  // A deployed project has its own binding. A copied skill can use the personal engine.
  const candidates = override ? [override] : [
    ...(fs.existsSync(binding) ? [root(local)] : []), root(home),
    pkgdir(portable,'native'), pkgdir(portable,'basic')
  ];
  for (const dir of candidates) {
    const manifest=path.join(dir,'package.json');
    if (!fs.existsSync(manifest)) continue;
    const pkg=JSON.parse(fs.readFileSync(manifest,'utf8'));
    if (!['claude-scholar-research-ppt','research-ppt-local'].includes(pkg.name) || pkg.version!==version)
      throw Error('Expected Research PPT '+version+'. Check RESEARCH_PPT_ENGINE.');
    if (!fs.existsSync(path.join(dir,'scripts/render.cjs'))) throw Error('Incomplete Research PPT engine.');
    return dir;
  }
  throw Error('Install Research PPT '+version+' using --setup or set RESEARCH_PPT_ENGINE. See references/setup.md.');
}
async function main(args) {
  if (args[0]==='--setup') {
    if(process.env.RESEARCH_PPT_ENGINE) throw Error('Resolve the RESEARCH_PPT_ENGINE override before setup.');
    await require('./setup.cjs')(args.slice(1),{archive,portable,pkgdir,version});
    args=['--probe'];
  }
  if (args.length===1 && args[0]==='--probe') {
    const info={version,node:process.version,packageAvailable:path.isAbsolute(archive)&&fs.existsSync(archive)};
    try {info.engine=locate();info.ready=true;}
    catch(error){info.ready=false;info.reason=error.message;process.exitCode=1;}
    console.log(JSON.stringify(info));return;
  }
  const engine=locate();
  if (args.length===1 && args[0]==='--engine-dir') return console.log(engine);
  if (args.length===1 && args[0]==='--studio-path') {
    const file=path.join(engine,'studio/Research-PPT-Studio.html');
    if(!fs.existsSync(file))throw Error('Install the complete release for offline Studio.');
    return console.log(file);
  }
  const cli=require(path.join(engine,'scripts/render.cjs'));
  if(typeof cli.main!=='function') throw Error('Incomplete Research PPT engine.');
  return cli.main(args);
}
Promise.resolve().then(()=>main(process.argv.slice(2))).catch(error=>{console.error(error.message);process.exitCode=1;});
