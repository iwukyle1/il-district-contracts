// Helper for districts whose websites block the automatic contract check (HTTP 403, e.g. Finalsite sites).
// Open the district's home page in a browser, then run in the console:
//   await eval(await (await fetch('https://raw.githubusercontent.com/iwukyle1/il-district-contracts/main/scripts/browser_sweep.js')).text())
// It reads up to ~24 of the site's own pages (HR, negotiations, transparency, board...) and lists links that look like
// union contracts. Add the right ones to data/contracts_manual.csv.
(async()=>{
const T0=Date.now(),H=location.origin,seen=new Set(),docs=new Map(),pages=[];
const NAV=/human.?res|personnel|employ|staff|negotiat|bargain|union|contract|agreement|business|financ|transparen|board|budget|fiscal|careers|hr\b|public.?info|foia|compensation/i;
const DOC=/\.pdf|resource-manager\/view|\/fs\/resource|drive\.google|docs\.google|boardbook|boarddocs|5il\.co|\/file\/|download|\/uploads?\/|\/documents?\//i;
const KEY=/agreement|contract|\bcba\b|bargain|negotiat|\bunion\b|association|federation|teachers.?council|\blocal\s?\d|\bmou\b|memorand|\bIEA\b|\bIFT\b|\bAFT\b|\bNEA\b|\bSEIU\b|\bIUOE\b/i;
const BAD=/vendor|\bbid|rfp|proposal|lease|intergovernmental|\biga\b|consult|transportation contract|bus contract|over \$|\$25,000|25k|purchas|procure|food service management|superintendent|administrator contracts? \(|policy|handbook|calendar|lunch|menu|student|athlet|registration|enroll/i;
function scan(doc,base){const out=[];for(const a of doc.querySelectorAll('a[href]')){let u;try{u=new URL(a.getAttribute('href'),base)}catch(e){continue}const t=(a.textContent||a.title||'').replace(/\s+/g,' ').trim(),hs=u.href;
 if(KEY.test(t+' '+decodeURIComponent(u.pathname))&&!BAD.test(t)&&(DOC.test(hs)||u.origin!==H)){if(!docs.has(hs))docs.set(hs,[t.slice(0,90),base.replace(H,'')]);}
 else if(KEY.test(t+' '+u.pathname)&&!BAD.test(t)&&u.origin===H&&!seen.has(u.href.split('#')[0])){out.push([u.href.split('#')[0],3]);}
 else if(NAV.test(t+' '+u.pathname)&&u.origin===H&&!seen.has(u.href.split('#')[0])){out.push([u.href.split('#')[0],/negotiat|bargain|union|contract|agreement|human.?res|personnel/i.test(t+u.pathname)?2:1]);}}return out}
let q=scan(document,location.href);seen.add(location.href.split('#')[0]);
let n=0;
while(q.length&&n<20&&Date.now()-T0<24000){q.sort((a,b)=>b[1]-a[1]);const batch=[];while(q.length&&batch.length<6){const [u]=q.shift();if(!seen.has(u)&&!/\.(pdf|jpg|png|docx?)$/i.test(u)){seen.add(u);batch.push(u)}}
 const res=await Promise.all(batch.map(async u=>{try{const c=new AbortController();setTimeout(()=>c.abort(),5000);const r=await fetch(u,{signal:c.signal});if(!r.ok||!/html/.test(r.headers.get('content-type')||''))return[];return scan(new DOMParser().parseFromString(await r.text(),'text/html'),u)}catch(e){return[]}}));
 n+=batch.length;for(const r of res)for(const x of r)if(!seen.has(x[0]))q.push(x);}
const yr=t=>Math.max(0,...(t.match(/20\d\d/g)||[]).map(Number));
const d=[...docs].map(([u,[t]])=>[t,u]).filter(([t,u])=>/\.pdf|resource|drive\.google|docs\.google|boardbook|boarddocs|5il\.co|finalsite|\/file|download|uploads|documents/i.test(u)&&!/memorand|\bmou\b|side agree|ADA compliant|job desc|stipend|coach|rotc|services|placement|nonpublic|therapy|vendor|lease/i.test(t))
 .sort((a,b)=>yr(b[0])-yr(a[0])).slice(0,10).map(([t,u])=>t.slice(0,70)+' | '+u);
return H+' n='+n+'\n'+d.join('\n');
})()
