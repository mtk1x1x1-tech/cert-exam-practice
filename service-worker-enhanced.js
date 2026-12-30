/* ===== v4 Complete Offline (API network-first) ===== */
const CACHE_VER='qbank-v4';
const APP_SHELL=['/','/static/css/rwd.css','/manifest.webmanifest','/static/icons/icon-192.png','/static/icons/icon-512.png','/offline.html'];
const API_PATTERNS=['/certs','/banks','/questions'];

self.addEventListener('install',e=>{
  e.waitUntil(caches.open(CACHE_VER).then(c=>c.addAll(APP_SHELL)));
  self.skipWaiting();
});
self.addEventListener('activate',e=>{
  e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k!==CACHE_VER).map(k=>caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener('fetch',e=>{
  const req=e.request;
  const url=new URL(req.url);
  // 1) API — network-first（前台隱藏立即生效），失敗才用快取
  if(API_PATTERNS.some(p=>url.pathname.startsWith(p))){
    e.respondWith(
      caches.open(CACHE_VER).then(async cache=>{
        try{
          const fresh=await fetch(req);
          if(fresh.ok)cache.put(req,fresh.clone());
          return fresh;
        }catch(err){
          const cached=await cache.match(req);
          return cached||Response.error();
        }
      })
    );
    return;
  }
  // 2) JSON / images
  if(url.pathname.endsWith('.json')||url.pathname.startsWith('/static/images/')){
    e.respondWith(
      caches.open(CACHE_VER).then(async cache=>{
        const cached=await cache.match(req);
        const fetchAndCache=fetch(req).then(r=>{if(r.ok)cache.put(req,r.clone());return r;}).catch(()=>cached||Response.error());
        return cached||fetchAndCache;
      })
    );
    return;
  }
  // 3) others
  e.respondWith(
    fetch(req).catch(()=>caches.match(req).then(r=>r||caches.match('/offline.html')))
  );
});
