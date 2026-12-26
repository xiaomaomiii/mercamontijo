/* MERCAMONTIJO 会员中心 · 离线应用壳缓存（不缓存任何 /api/ 数据） */
var CACHE = 'mm-vip-shell-v1';
var ASSETS = [
  '/',
  '/assets/favicon.svg',
  '/assets/apple-touch-icon.png',
  '/assets/logo-mark.png',
  '/assets/store.jpg',
  '/vendor/JsBarcode.all.min.js'
];

self.addEventListener('install', function(e){
  e.waitUntil(caches.open(CACHE).then(function(c){
    return c.addAll(ASSETS).catch(function(){});
  }).then(function(){ return self.skipWaiting(); }));
});

self.addEventListener('activate', function(e){
  e.waitUntil(caches.keys().then(function(keys){
    return Promise.all(keys.filter(function(k){ return k !== CACHE; }).map(function(k){ return caches.delete(k); }));
  }).then(function(){ return self.clients.claim(); }));
});

self.addEventListener('fetch', function(e){
  var req = e.request;
  if(req.method !== 'GET') return;
  var u;
  try{ u = new URL(req.url); }catch(err){ return; }
  if(u.origin !== self.location.origin || u.pathname.indexOf('/api/') === 0) return;
  e.respondWith(
    fetch(req).then(function(r){
      if(r && r.ok){
        var cp = r.clone();
        caches.open(CACHE).then(function(c){ c.put(req, cp); }).catch(function(){});
      }
      return r;
    }).catch(function(){
      return caches.match(req).then(function(hit){ return hit || caches.match('/'); });
    })
  );
});
