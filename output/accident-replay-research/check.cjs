// Optional browser verification against an already running research dashboard.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
 const b=await chromium.launch({channel:'chrome',headless:true,args:['--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
 const page=await b.newPage({viewport:{width:1340,height:840}});
 const errors=[];
 page.on('pageerror',e=>{console.error(e);errors.push(e.message)});
 page.on('console',m=>{if(m.type()==='error')console.log(m.text().slice(0,200))});
 const url='http://127.0.0.1:'+(process.env.PORT||18749)+'/';
 await page.route('**/*',r=>r.request().url().startsWith(url)?r.continue():r.abort());
 try{
   await page.goto(url);
   await page.waitForFunction(()=>document.getElementById('gap')?.textContent.length,{},{timeout:13000});
   console.log(await page.locator('#collisionBox').innerText());
   await page.waitForTimeout(900);
   if(process.env.PREVIEW)await page.screenshot({path:process.env.PREVIEW+'.png'});
   for(const shift of [false,true]){
     await page.locator('#shift').setChecked(shift);
     const levels=await page.evaluate(()=>{
       const results=[],seek=document.getElementById('seek');
       for(let t=-60;t<=0;++t){
         seek.value=t;seek.dispatchEvent(new Event('input'));
         const level=document.querySelector('#collisionBox li')?.className||'none';
         if(results.at(-1)?.level!==level)results.push({t,level});
         if(aircraftStates.length!==2 || aircraftEntities.size!==2)throw Error('Unexpected aircraft count');
         for(const ac of aircraftStates){
           const p=Cesium.Cartographic.fromCartesian(aircraftEntities.get(ac.hex).position.getValue(viewer.clock.currentTime));
           if(Math.abs(Cesium.Math.toDegrees(p.latitude)-ac.lat)>1e-6 || Math.abs(Cesium.Math.toDegrees(p.longitude)-ac.lon)>1e-6)throw Error('Position mismatch');
           if(ac.ms>(t-(document.querySelector('#shift').checked && ac.hex==='A2CEE7'?20:0))*1000)throw Error('Future observation');
         }
       }
       return results;
     });
     console.log(shift?'Shift':'Recorded',levels);
     if (!shift) assert.deepEqual(levels.map(x=>[x.t,x.level]),[[-60,'none'],[-27,'risk-low'],[-24,'risk-medium'],[-12,'risk-high']]);
     else {
       assert(levels.some(x=>x.level==='risk-high' && x.t===-34));
       assert.deepEqual(levels.at(-1),{t:-19,level:'none'});
     }
   }
   await page.locator('#start').click();
   await page.locator('#speed').selectOption('4');
   await page.locator('#play').click();
   await page.waitForFunction(()=>Number(document.getElementById('seek').value)>-58);
   await page.locator('#play').click();
   assert.equal(await page.locator('#play').innerText(),'Play');
   await page.locator('#shift').uncheck();
   await page.locator('#seek').evaluate(e=>{e.value=-22;e.dispatchEvent(new Event('input'))});
   await page.setViewportSize({width:390,height:844});
   await page.waitForTimeout(700);
   if(process.env.PREVIEW)await page.screenshot({path:process.env.PREVIEW+'-mobile.png'});
   assert.deepEqual(errors,[]);
 }finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
