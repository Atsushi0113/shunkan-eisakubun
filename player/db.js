/*
 * db.js — IndexedDB による教材・音声・学習状態の永続化モジュール（グローバル関数方式・ESモジュール不使用）
 *
 * INTERFACES.md §4 に基づく実装。zipread.js（readZip）より後に読み込むこと。
 *
 * IndexedDB名 "shunkan_player" version 1。objectStore:
 *   "courses": keyPath "id"
 *     → {id, title, source_url, created_at, imported_at, sentences:[{no,en,ja,en_audio,ja_audio}]}
 *   "audio":   keyPath ["courseId","name"]
 *     → {courseId, name, blob}   // blob: audio/mpeg の Blob
 *   "state":   keyPath "courseId"
 *     → {courseId, selected:[no...], lastNo, settings:{pauseSec, rate, showEn, selectedOnly}}
 *
 * グローバルAPI（全て Promise を返す）:
 *   dbImportZip(arrayBuffer) -> course
 *   dbListCourses() -> [{id,title,created_at,sentenceCount}]
 *   dbGetCourse(id) -> course
 *   dbGetAudioURL(courseId, name) -> objectURL文字列
 *   dbDeleteCourse(id)
 *   dbGetState(courseId)
 *   dbSaveState(state)
 *
 * XSS対策: en/ja テキストは表示時に textContent でのみ挿入すること（innerHTML禁止。app.js側の責務）。
 */

(function () {
  "use strict";

  /** IndexedDB データベース名 */
  const DB_NAME = "shunkan_player";
  /** IndexedDB バージョン */
  const DB_VERSION = 1;
  /** manifest 内の音声パスの許容パターン */
  const AUDIO_PATH_RE = /^audio\/(en|ja)_\d{3,}\.mp3$/;

  /** データベース接続の共有 Promise（初回オープン後に使い回す） */
  let dbPromise = null;

  /**
   * データベースを開く（必要ならストアを作成する）。
   * @returns {Promise<IDBDatabase>} 接続済みデータベース
   */
  function openDB() {
    if (dbPromise !== null) {
      return dbPromise;
    }
    dbPromise = new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains("courses")) {
          db.createObjectStore("courses", { keyPath: "id" });
        }
        if (!db.objectStoreNames.contains("audio")) {
          db.createObjectStore("audio", { keyPath: ["courseId", "name"] });
        }
        if (!db.objectStoreNames.contains("state")) {
          db.createObjectStore("state", { keyPath: "courseId" });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => {
        dbPromise = null; // 次回呼び出しで再試行できるようにする
        reject(
          new Error(
            "データベースを開けませんでした。Safariのプライベートブラウズ中は教材を保存できません。"
          )
        );
      };
    });
    return dbPromise;
  }

  /**
   * IDBRequest を Promise 化する（読み取り用）。
   * @param {IDBRequest} request 対象リクエスト
   * @param {string} errorMessage 失敗時の日本語メッセージ
   * @returns {Promise<*>} request.result
   */
  function requestToPromise(request, errorMessage) {
    return new Promise((resolve, reject) => {
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(new Error(errorMessage));
    });
  }

  /**
   * 書き込みトランザクションの完了(oncomplete)を待つ Promise を返す。
   * @param {IDBTransaction} tx 対象トランザクション
   * @param {string} errorMessage 失敗時の日本語メッセージ
   * @returns {Promise<void>} 完了で resolve
   */
  function transactionDone(tx, errorMessage) {
    return new Promise((resolve, reject) => {
      tx.oncomplete = () => resolve();
      const fail = () => {
        // 原因の DOMException 名を併記して診断可能にする
        const cause = tx.error;
        const detail = cause && cause.name
          ? "（" + cause.name + (cause.message ? ": " + cause.message : "") + "）"
          : "";
        reject(new Error(errorMessage + detail));
      };
      tx.onerror = fail;
      tx.onabort = fail;
    });
  }

  /**
   * ストレージ使用量・上限の概況テキストを返す（取得できない環境では空文字列）。
   * @returns {Promise<string>} 例 "（ストレージ使用状況: 120MB / 950MB）"
   */
  async function storageInfoText() {
    try {
      if (navigator.storage && navigator.storage.estimate) {
        const est = await navigator.storage.estimate();
        if (est && typeof est.quota === "number" && est.quota > 0) {
          const used = Math.round((est.usage || 0) / 1048576);
          const quota = Math.round(est.quota / 1048576);
          return "（ストレージ使用状況: " + used + "MB / " + quota + "MB）";
        }
      }
    } catch (e) { /* noop */ }
    return "";
  }

  /**
   * 指定教材の音声レコードをすべて削除する（インポート途中失敗時の掃除用）。
   * @param {IDBDatabase} db オープン済みDB
   * @param {string} courseId 教材ID
   * @returns {Promise<void>} 削除完了で resolve
   */
  function deleteAudioOfCourse(db, courseId) {
    return new Promise((resolve, reject) => {
      const tx = db.transaction("audio", "readwrite");
      tx.oncomplete = () => resolve();
      tx.onabort = () => reject(tx.error || new Error("audio cleanup aborted"));
      const range = IDBKeyRange.bound([courseId], [courseId, []]);
      const req = tx.objectStore("audio").openCursor(range);
      req.onsuccess = () => {
        const cursor = req.result;
        if (cursor) {
          cursor.delete();
          cursor.continue();
        }
      };
    });
  }

  /**
   * manifest.json の内容を検証し、保存用の course オブジェクトを構築する。
   * @param {Object} manifest パース済み manifest
   * @param {Map<string, Uint8Array>} files readZip の結果（zip内実在チェック用）
   * @returns {Object} course オブジェクト（id, title, source_url, created_at, imported_at, sentences）
   * @throws {Error} 検証に失敗した場合（日本語メッセージ）
   */
  function validateManifest(manifest, files) {
    if (manifest === null || typeof manifest !== "object" || Array.isArray(manifest)) {
      throw new Error("manifest.json の形式が不正です。");
    }
    if (manifest.format_version !== 1) {
      throw new Error(
        "この教材パッケージの形式には対応していません（format_version が 1 ではありません）。"
      );
    }
    if (typeof manifest.title !== "string" || manifest.title === "") {
      throw new Error("manifest.json のタイトル（title）が不正です。");
    }
    if (!Array.isArray(manifest.sentences) || manifest.sentences.length === 0) {
      throw new Error("manifest.json に文データ（sentences）がありません。");
    }

    const sentences = [];
    const seenNo = new Set();
    for (let i = 0; i < manifest.sentences.length; i++) {
      const s = manifest.sentences[i];
      const label = "文データ " + (i + 1) + " 件目";
      if (s === null || typeof s !== "object" || Array.isArray(s)) {
        throw new Error(label + "の形式が不正です。");
      }
      if (typeof s.no !== "number" || !Number.isInteger(s.no) || s.no <= 0) {
        throw new Error(label + "の番号（no）が不正です。");
      }
      if (seenNo.has(s.no)) {
        throw new Error("文番号 " + s.no + " が重複しています。");
      }
      seenNo.add(s.no);
      if (typeof s.en !== "string") {
        throw new Error(label + "の英文（en）が不正です。");
      }
      if (typeof s.ja !== "string") {
        throw new Error(label + "の和訳（ja）が不正です。");
      }
      for (const key of ["en_audio", "ja_audio"]) {
        const path = s[key];
        if (typeof path !== "string" || !AUDIO_PATH_RE.test(path)) {
          throw new Error(label + "の音声パス（" + key + "）が不正です。");
        }
        if (!files.has(path)) {
          throw new Error("ZIP内に音声ファイルが見つかりません: " + path);
        }
      }
      sentences.push({
        no: s.no,
        en: s.en,
        ja: s.ja,
        en_audio: s.en_audio,
        ja_audio: s.ja_audio,
      });
    }

    return {
      id: makeCourseId(),
      title: manifest.title,
      source_url: typeof manifest.source_url === "string" ? manifest.source_url : "",
      created_at: typeof manifest.created_at === "string" ? manifest.created_at : "",
      imported_at: new Date().toISOString(),
      sentences: sentences,
    };
  }

  /**
   * 教材IDを生成する。crypto.randomUUID はセキュアコンテキスト（https/localhost）
   * 限定のため、http 経由（LAN内での試用等）では乱数ベースのUUID形式にフォールバックする。
   * @returns {string} 一意なID文字列
   */
  function makeCourseId() {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    let hex = "";
    for (let i = 0; i < bytes.length; i++) {
      hex += bytes[i].toString(16).padStart(2, "0");
    }
    return (
      hex.slice(0, 8) + "-" + hex.slice(8, 12) + "-" + hex.slice(12, 16) +
      "-" + hex.slice(16, 20) + "-" + hex.slice(20)
    );
  }

  /**
   * 教材ZIP（ArrayBuffer）を検証してデータベースへ取り込む。
   * @param {ArrayBuffer} arrayBuffer 教材ZIPのバイナリ
   * @returns {Promise<Object>} 保存した course オブジェクト
   * @throws {Error} ZIP不正・manifest不正・保存失敗の場合（日本語メッセージ）
   */
  async function dbImportZip(arrayBuffer) {
    const files = await readZip(arrayBuffer);

    const manifestBytes = files.get("manifest.json");
    if (manifestBytes === undefined) {
      throw new Error(
        "ZIP内に manifest.json が見つかりません。教材パッケージのZIPファイルを選択してください。"
      );
    }
    let manifest;
    try {
      manifest = JSON.parse(new TextDecoder("utf-8").decode(manifestBytes));
    } catch (e) {
      throw new Error("manifest.json を読み取れませんでした（JSONとして解析できません）。");
    }

    const course = validateManifest(manifest, files);

    // 参照されている音声ファイルだけを保存する
    const audioNames = new Set();
    for (const s of course.sentences) {
      audioNames.add(s.en_audio);
      audioNames.add(s.ja_audio);
    }

    // iOSでのデータ退避を抑えるため、永続ストレージを要求しておく（拒否されても続行）
    try {
      if (navigator.storage && navigator.storage.persist) {
        await navigator.storage.persist();
      }
    } catch (e) { /* noop */ }

    const db = await openDB();
    const nameList = Array.from(audioNames);
    // iOS Safari は大量のレコードを単一トランザクションで書き込むと空き容量が
    // あっても QuotaExceededError で失敗することがあるため、チャンク分割して保存する。
    const CHUNK_SIZE = 40;
    try {
      for (let i = 0; i < nameList.length; i += CHUNK_SIZE) {
        const chunk = nameList.slice(i, i + CHUNK_SIZE);
        const tx = db.transaction("audio", "readwrite");
        const done = transactionDone(tx, "教材の保存に失敗しました。");
        const audioStore = tx.objectStore("audio");
        for (const name of chunk) {
          // subarray のまま構造化複製すると ZIP 全体のバッファごと保存されるため、
          // 必ず slice() でそのファイル分だけの独立バッファにコピーする。
          // Blob 保存は WebKit の IndexedDB で不安定なため ArrayBuffer で保存する。
          const data = files.get(name).slice().buffer;
          audioStore.put({ courseId: course.id, name: name, data: data });
        }
        await done;
      }
      // 全音声の保存が完了してから教材本体を書き込む
      // （途中失敗した教材が一覧に現れないようにするため）
      const tx = db.transaction("courses", "readwrite");
      const done = transactionDone(tx, "教材の保存に失敗しました。");
      tx.objectStore("courses").put(course);
      await done;
      return course;
    } catch (err) {
      // 途中まで書き込んだ音声を掃除してからエラーを通知する
      try {
        await deleteAudioOfCourse(db, course.id);
      } catch (cleanupErr) { /* noop */ }
      const info = await storageInfoText();
      throw new Error((err && err.message ? err.message : String(err)) + info);
    }
  }

  /**
   * 保存済み教材の一覧を取得する。
   * @returns {Promise<Array<Object>>} [{id, title, created_at, sentenceCount}] の配列
   */
  async function dbListCourses() {
    const db = await openDB();
    const tx = db.transaction("courses", "readonly");
    const records = await requestToPromise(
      tx.objectStore("courses").getAll(),
      "教材一覧の取得に失敗しました。"
    );
    return records.map((c) => ({
      id: c.id,
      title: c.title,
      created_at: c.created_at,
      sentenceCount: Array.isArray(c.sentences) ? c.sentences.length : 0,
    }));
  }

  /**
   * 教材を1件取得する。
   * @param {string} id 教材ID
   * @returns {Promise<Object>} course オブジェクト
   * @throws {Error} 見つからない場合（日本語メッセージ）
   */
  async function dbGetCourse(id) {
    const db = await openDB();
    const tx = db.transaction("courses", "readonly");
    const course = await requestToPromise(
      tx.objectStore("courses").get(id),
      "教材の取得に失敗しました。"
    );
    if (course === undefined) {
      throw new Error("指定された教材が見つかりません。");
    }
    return course;
  }

  /**
   * 音声Blobの objectURL を取得する。
   * 呼び出し側は使用後に URL.revokeObjectURL で解放すること。
   * @param {string} courseId 教材ID
   * @param {string} name zip内パス（例 "audio/en_001.mp3"）
   * @returns {Promise<string>} objectURL 文字列
   * @throws {Error} 音声が見つからない場合（日本語メッセージ）
   */
  async function dbGetAudioURL(courseId, name) {
    const db = await openDB();
    const tx = db.transaction("audio", "readonly");
    const record = await requestToPromise(
      tx.objectStore("audio").get([courseId, name]),
      "音声データの取得に失敗しました。"
    );
    if (record === undefined) {
      throw new Error("音声データが見つかりません: " + name);
    }
    // 新形式(data: ArrayBuffer)と旧形式(blob: Blob)の両方に対応する
    let blob;
    if (record.blob instanceof Blob) {
      blob = record.blob;
    } else if (record.data instanceof ArrayBuffer) {
      blob = new Blob([record.data], { type: "audio/mpeg" });
    } else {
      throw new Error("音声データの形式が不正です: " + name);
    }
    return URL.createObjectURL(blob);
  }

  /**
   * 教材と関連データ（音声・学習状態）を削除する。
   * @param {string} id 教材ID
   * @returns {Promise<void>} 削除完了で resolve
   * @throws {Error} 削除に失敗した場合（日本語メッセージ）
   */
  async function dbDeleteCourse(id) {
    const db = await openDB();
    const tx = db.transaction(["courses", "audio", "state"], "readwrite");
    const done = transactionDone(tx, "教材の削除に失敗しました。");

    tx.objectStore("courses").delete(id);
    tx.objectStore("state").delete(id);

    // 複合キー ["courseId","name"] のうち courseId が一致する範囲を全削除
    // （上限 [id, []] : IndexedDBのキー順序で配列は全ての文字列より大きい）
    const range = IDBKeyRange.bound([id], [id, []]);
    const cursorReq = tx.objectStore("audio").openCursor(range);
    cursorReq.onsuccess = () => {
      const cursor = cursorReq.result;
      if (cursor !== null) {
        cursor.delete();
        cursor.continue();
      }
    };

    await done; // トランザクション完了(oncomplete)を待ってから resolve
  }

  /**
   * 学習状態を取得する。
   * @param {string} courseId 教材ID
   * @returns {Promise<Object|null>} state オブジェクト。未保存なら null
   */
  async function dbGetState(courseId) {
    const db = await openDB();
    const tx = db.transaction("state", "readonly");
    const state = await requestToPromise(
      tx.objectStore("state").get(courseId),
      "学習状態の取得に失敗しました。"
    );
    return state === undefined ? null : state;
  }

  /**
   * 学習状態を保存する（上書き）。
   * @param {Object} state {courseId, selected, lastNo, settings} 形式のオブジェクト
   * @returns {Promise<void>} 保存完了で resolve
   * @throws {Error} state が不正・保存失敗の場合（日本語メッセージ）
   */
  async function dbSaveState(state) {
    if (state === null || typeof state !== "object" || typeof state.courseId !== "string") {
      throw new Error("学習状態の保存に失敗しました（データ形式が不正です）。");
    }
    const db = await openDB();
    const tx = db.transaction("state", "readwrite");
    const done = transactionDone(tx, "学習状態の保存に失敗しました。");
    tx.objectStore("state").put(state);
    await done; // トランザクション完了(oncomplete)を待ってから resolve
  }

  // グローバル公開（非module・グローバル関数方式）
  globalThis.dbImportZip = dbImportZip;
  globalThis.dbListCourses = dbListCourses;
  globalThis.dbGetCourse = dbGetCourse;
  globalThis.dbGetAudioURL = dbGetAudioURL;
  globalThis.dbDeleteCourse = dbDeleteCourse;
  globalThis.dbGetState = dbGetState;
  globalThis.dbSaveState = dbSaveState;
})();
