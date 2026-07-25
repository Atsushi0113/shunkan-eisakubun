/*
 * sw.js — 瞬間英作文プレーヤーの Service Worker
 *
 * アプリ殻（シェル）のみをキャッシュする。教材データ（IndexedDB 内の
 * manifest・音声 Blob・objectURL）は絶対にキャッシュしない。
 * INTERFACES.md §4 の契約に従う。
 */

"use strict";

var CACHE_NAME = "shell-v3";

var SHELL_ASSETS = [
  "./",
  "./index.html",
  "./styles.css",
  "./app.js",
  "./db.js",
  "./zipread.js",
  "./manifest.webmanifest",
  "./icons/icon-192.png",
  "./icons/icon-512.png"
];

/* install: アプリ殻を一括キャッシュし、待機せず即時有効化する */
self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      return cache.addAll(SHELL_ASSETS);
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

/* activate: 旧バージョンのキャッシュを削除し、既存クライアントを即時制御 */
self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches
      .keys()
      .then(function (keys) {
        return Promise.all(
          keys
            .filter(function (key) {
              return key !== CACHE_NAME;
            })
            .map(function (key) {
              return caches.delete(key);
            })
        );
      })
      .then(function () {
        return self.clients.claim();
      })
  );
});

/*
 * fetch: same-origin の GET のみ cache-first。
 * キャッシュに無ければネットワークへ。ネットワーク失敗時は
 * ナビゲーションリクエストに限りキャッシュ済み index.html へフォールバック。
 */
self.addEventListener("fetch", function (event) {
  var request = event.request;

  if (request.method !== "GET") {
    return;
  }

  var url = new URL(request.url);
  if (url.origin !== self.location.origin) {
    return;
  }

  event.respondWith(
    caches.match(request).then(function (cached) {
      if (cached) {
        return cached;
      }
      return fetch(request).catch(function (err) {
        if (request.mode === "navigate") {
          return caches.match("./index.html").then(function (fallback) {
            if (fallback) {
              return fallback;
            }
            throw err;
          });
        }
        throw err;
      });
    })
  );
});
