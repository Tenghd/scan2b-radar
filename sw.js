/* 极简 service worker：只为了让安卓 Chrome 认为站点可安装。
   不做任何缓存，所有请求原样走网络，保证打开的永远是最新一轮扫描结果。 */
self.addEventListener("install", function () {
  self.skipWaiting();
});

self.addEventListener("activate", function (e) {
  e.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", function (e) {
  /* 直通，不拦截、不缓存 */
});