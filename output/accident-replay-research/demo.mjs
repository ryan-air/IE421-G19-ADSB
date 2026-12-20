// Stage a disposable local Spring dashboard. Run this file with Node 22+.
import {mkdtempSync, readFileSync, writeFileSync, copyFileSync, rmSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import {execFileSync} from 'node:child_process';
import {tmpdir} from 'node:os';
import {join,resolve,dirname} from 'node:path';
import {createHash} from 'node:crypto';
const here=dirname(fileURLToPath(import.meta.url));
const repo=resolve(here, '../..');
const src=resolve(process.argv[2] || join(repo,'core/build/manual-run/group05'));
const hash=createHash('sha256').update(readFileSync(join(src,'public/atc_collision_tracker.js'))).digest('hex');
if (hash!=='90247ce45184f9403def6983dea2eb14eeedb8a5fa7264ba99d4a5bf0955547a')
  throw Error('Expected the pinned Spring 2025 Group 05 source.');
const run=mkdtempSync(join(tmpdir(),'cen21fa215-'));
const stage=join(run,'spring'), pub=join(stage,'public');
for (const signal of ['SIGINT','SIGTERM']) process.once(signal,()=>process.exit(0));
process.on('exit',()=>rmSync(run,{force:true,recursive:true}));
execFileSync(process.execPath,[join(repo,'bench/group05/prepare.mjs'),src,stage,'--without-workbench'],
  {env:{...process.env,GROUP05_OFFLINE_IMAGERY:'1',GROUP05_TYPE_LOOKUP:''},stdio:'inherit'});
const original=readFileSync(join(pub,'index.html'),'utf8');
const start='<script src="config-fetch.js"></script>';
if (!original.includes(start)) throw Error('Unexpected dashboard version');
writeFileSync(join(pub,'index.html'), original.replace(start,'<script src="centennial.js"></script>'+start));
copyFileSync(join(here,'centennial.csv'),join(pub,'centennial.csv'));
copyFileSync(join(here,'centennial.js'),join(pub,'centennial.js'));
process.env.PORT ||= '18749';
process.env.CESIUM_ION_TOKEN='';
process.chdir(stage);
await import(join(stage,'server.js'));
