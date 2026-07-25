/* app.js — 瞬間英作文プレーヤー（再生ステートマシン・画面制御）
 * 読み込み順: zipread.js → db.js → app.js（非module・グローバル関数を使用）
 * UIは全て日本語。単一の Audio インスタンスを使い回す（iOS自動再生対策）。
 */
(function () {
  "use strict";

  // ---------- 定数 ----------
  var EN_GAP_MS = 800; // 英語音声後の待ち時間（ミリ秒）
  var SILENT_WAV =
    "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";
  var DEFAULT_SETTINGS = {
    pauseSec: 5,
    rate: 1.0,
    showEn: false,
    selectedOnly: false
  };

  // ---------- 状態 ----------
  var audio = null;            // 単一の Audio インスタンス（使い回し）
  var audioUnlocked = false;   // 初回タップで unlock 済みか
  var currentCourse = null;    // dbGetCourse の結果
  var courseState = null;      // {courseId, selected:[no...], lastNo, settings:{...}}
  var currentIndex = 0;        // currentCourse.sentences のインデックス
  var playing = false;         // 連続再生中か
  var playToken = 0;           // 早押し割り込み用トークン（増加で旧シーケンス無効化）
  var timers = [];             // 進行中の setTimeout ID
  var currentObjectURL = null; // 再生中音声の objectURL
  var rowEls = [];             // 文リストの行要素

  // ---------- DOM ----------
  var screenList = document.getElementById("screen-list");
  var screenPractice = document.getElementById("screen-practice");
  var fileInput = document.getElementById("file-input");
  var importStatus = document.getElementById("import-status");
  var courseListEl = document.getElementById("course-list");
  var emptyMessage = document.getElementById("empty-message");
  var btnBack = document.getElementById("btn-back");
  var practiceTitle = document.getElementById("practice-title");
  var practicePos = document.getElementById("practice-pos");
  var sentenceListEl = document.getElementById("sentence-list");
  var settingsPanel = document.getElementById("settings-panel");
  var rangePause = document.getElementById("range-pause");
  var pauseValue = document.getElementById("pause-value");
  var rangeRate = document.getElementById("range-rate");
  var rateValue = document.getElementById("rate-value");
  var chkSelectedOnly = document.getElementById("chk-selected-only");
  var btnPrev = document.getElementById("btn-prev");
  var btnRepeat = document.getElementById("btn-repeat");
  var btnPlay = document.getElementById("btn-play");
  var btnNext = document.getElementById("btn-next");
  var btnShowEn = document.getElementById("btn-show-en");
  var btnSettings = document.getElementById("btn-settings");

  // ---------- ユーティリティ ----------

  function messageOf(err) {
    // エラーオブジェクトから日本語表示用のメッセージを取り出す
    if (err && typeof err.message === "string" && err.message) return err.message;
    return String(err);
  }

  function schedule(token, ms, fn) {
    // トークン検査付き setTimeout（早押し時は全クリアされる）
    var id = setTimeout(function () {
      var pos = timers.indexOf(id);
      if (pos !== -1) timers.splice(pos, 1);
      if (token !== playToken) return;
      fn();
    }, ms);
    timers.push(id);
  }

  function clearTimers() {
    for (var i = 0; i < timers.length; i++) clearTimeout(timers[i]);
    timers = [];
  }

  function revokeCurrentURL() {
    if (currentObjectURL) {
      try { URL.revokeObjectURL(currentObjectURL); } catch (e) { /* noop */ }
      currentObjectURL = null;
    }
  }

  function applyRate() {
    var rate = courseState ? courseState.settings.rate : 1.0;
    try { audio.preservesPitch = true; } catch (e) { /* noop */ }
    try { audio.webkitPreservesPitch = true; } catch (e) { /* noop */ }
    try {
      audio.defaultPlaybackRate = rate;
      audio.playbackRate = rate;
    } catch (e) { /* noop */ }
  }

  function unlockAudio() {
    // 初回のユーザー操作で無音WAVを再生し、以降の src 差し替え→play() を許可させる
    if (audioUnlocked) return;
    audioUnlocked = true;
    try {
      audio.src = SILENT_WAV;
      var p = audio.play();
      if (p && typeof p.then === "function") {
        // 再生開始前に同期 pause() すると unlock が成立しない iOS があるため、
        // play() の解決後に停止する
        p.then(function () { audio.pause(); }).catch(function () { /* noop */ });
      }
    } catch (e) { /* noop */ }
  }

  function saveState() {
    if (!courseState) return;
    dbSaveState(courseState).catch(function (err) {
      console.log("failed to save state: " + messageOf(err));
    });
  }

  // ---------- 再生順序 ----------

  function getOrder() {
    // 現在の設定に応じた再生順（sentences のインデックス列）と、ループ有無を返す
    var sentences = currentCourse.sentences;
    var indices = [];
    var i;
    if (courseState.settings.selectedOnly) {
      var sel = {};
      for (i = 0; i < courseState.selected.length; i++) sel[courseState.selected[i]] = true;
      for (i = 0; i < sentences.length; i++) {
        if (sel[sentences[i].no]) indices.push(i);
      }
      return { indices: indices, loop: true };
    }
    for (i = 0; i < sentences.length; i++) indices.push(i);
    return { indices: indices, loop: false };
  }

  function nextIndex(index, order) {
    var ind = order.indices;
    if (ind.length === 0) return -1;
    var pos = ind.indexOf(index);
    if (pos !== -1) {
      if (pos + 1 < ind.length) return ind[pos + 1];
      return order.loop ? ind[0] : -1;
    }
    for (var i = 0; i < ind.length; i++) {
      if (ind[i] > index) return ind[i];
    }
    return order.loop ? ind[0] : -1;
  }

  function prevIndex(index, order) {
    var ind = order.indices;
    if (ind.length === 0) return -1;
    var pos = ind.indexOf(index);
    if (pos !== -1) {
      if (pos - 1 >= 0) return ind[pos - 1];
      return order.loop ? ind[ind.length - 1] : -1;
    }
    for (var i = ind.length - 1; i >= 0; i--) {
      if (ind[i] < index) return ind[i];
    }
    return order.loop ? ind[ind.length - 1] : -1;
  }

  function normalizeToOrder(index, order) {
    // index が再生順に含まれていればそのまま、含まれなければ次の対象文（無ければ先頭）へ
    var ind = order.indices;
    if (ind.indexOf(index) !== -1) return index;
    for (var i = 0; i < ind.length; i++) {
      if (ind[i] >= index) return ind[i];
    }
    return ind[0];
  }

  // ---------- 再生ステートマシン ----------

  function stopPlayback() {
    // 再生停止: トークン無効化 → タイマー全クリア → audio.pause() → objectURL 解放
    playToken++;
    clearTimers();
    try { audio.pause(); } catch (e) { /* noop */ }
    revokeCurrentURL();
    playing = false;
    updatePlayButton();
  }

  function startPlaybackAt(index) {
    stopPlayback();
    var order = getOrder();
    if (order.indices.length === 0) {
      alert("再生できる文がありません。「選択した文のみループ」がONの場合は、文をチェックしてください。");
      return;
    }
    index = normalizeToOrder(index, order);
    playing = true;
    updatePlayButton();
    playSentence(index);
  }

  function playSentence(index) {
    // 1文の再生シーケンス: 日本語 → ポーズ(pauseSec) → 英語 → 0.8秒 → 次文へ
    var token = ++playToken;
    var sentence = currentCourse.sentences[index];
    setCurrentIndex(index, true);
    playFile(sentence.ja_audio, token, function () {
      schedule(token, courseState.settings.pauseSec * 1000, function () {
        playFile(sentence.en_audio, token, function () {
          schedule(token, EN_GAP_MS, function () {
            advance(token, index);
          });
        });
      });
    });
  }

  function playFile(name, token, onDone) {
    dbGetAudioURL(currentCourse.id, name).then(function (url) {
      if (token !== playToken) {
        try { URL.revokeObjectURL(url); } catch (e) { /* noop */ }
        return;
      }
      revokeCurrentURL();
      currentObjectURL = url;
      audio.onended = function () {
        if (token !== playToken) return;
        revokeCurrentURL();
        onDone();
      };
      audio.src = url;
      applyRate();
      var p = audio.play();
      if (p && typeof p.catch === "function") {
        p.catch(function (err) {
          if (token !== playToken) return;
          console.log("audio.play() failed: " + messageOf(err));
          stopPlayback();
          alert("音声を再生できませんでした。もう一度「再生」をタップしてください。");
        });
      }
    }).catch(function (err) {
      if (token !== playToken) return;
      console.log("failed to get audio url: " + messageOf(err));
      stopPlayback();
      alert("音声データの読み込みに失敗しました: " + messageOf(err));
    });
  }

  function advance(token, index) {
    if (token !== playToken) return;
    var order = getOrder();
    var next = nextIndex(index, order);
    if (next === -1) {
      // 全文モードで最終文まで再生 → 停止
      stopPlayback();
      return;
    }
    playSentence(next);
  }

  // ---------- 文リスト・現在文表示 ----------

  function setCurrentIndex(index, save) {
    currentIndex = index;
    for (var i = 0; i < rowEls.length; i++) {
      if (i === index) rowEls[i].classList.add("current");
      else rowEls[i].classList.remove("current");
    }
    var total = currentCourse ? currentCourse.sentences.length : 0;
    practicePos.textContent = (index + 1) + " / " + total;
    var row = rowEls[index];
    if (row) {
      try {
        row.scrollIntoView({ block: "center", behavior: "smooth" });
      } catch (e) {
        row.scrollIntoView();
      }
    }
    if (save && courseState) {
      courseState.lastNo = currentCourse.sentences[index].no;
      saveState();
    }
  }

  function updatePlayButton() {
    btnPlay.textContent = playing ? "停止" : "再生";
    if (playing) btnPlay.classList.add("playing");
    else btnPlay.classList.remove("playing");
  }

  function renderSentenceList() {
    sentenceListEl.textContent = "";
    rowEls = [];
    var selectedSet = {};
    var i;
    for (i = 0; i < courseState.selected.length; i++) selectedSet[courseState.selected[i]] = true;

    var sentences = currentCourse.sentences;
    for (i = 0; i < sentences.length; i++) {
      (function (idx) {
        var s = sentences[idx];
        var row = document.createElement("div");
        row.className = "sentence-row";

        var num = document.createElement("span");
        num.className = "sentence-no";
        num.textContent = String(s.no);

        var texts = document.createElement("div");
        texts.className = "sentence-texts";
        var ja = document.createElement("div");
        ja.className = "sentence-ja";
        ja.textContent = s.ja; // XSS対策: textContent のみ使用（innerHTML禁止）
        var en = document.createElement("div");
        en.className = "sentence-en";
        en.textContent = s.en; // XSS対策: textContent のみ使用（innerHTML禁止）
        texts.appendChild(ja);
        texts.appendChild(en);

        var checkWrap = document.createElement("label");
        checkWrap.className = "sentence-check";
        var cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = !!selectedSet[s.no];
        cb.addEventListener("change", function () {
          onCheckboxChange(s.no, cb.checked);
        });
        checkWrap.addEventListener("click", function (ev) {
          ev.stopPropagation(); // 行タップによるジャンプと分離
        });
        checkWrap.appendChild(cb);

        row.appendChild(num);
        row.appendChild(texts);
        row.appendChild(checkWrap);

        row.addEventListener("click", function () {
          unlockAudio();
          if (playing) startPlaybackAt(idx);
          else setCurrentIndex(idx, true);
        });

        sentenceListEl.appendChild(row);
        rowEls.push(row);
      })(i);
    }
    applyShowEn();
  }

  function onCheckboxChange(no, checked) {
    var set = {};
    var i;
    for (i = 0; i < courseState.selected.length; i++) set[courseState.selected[i]] = true;
    if (checked) set[no] = true;
    else delete set[no];
    var result = [];
    for (i = 0; i < currentCourse.sentences.length; i++) {
      var n = currentCourse.sentences[i].no;
      if (set[n]) result.push(n);
    }
    courseState.selected = result;
    saveState();
  }

  function applyShowEn() {
    var on = courseState && courseState.settings.showEn;
    if (on) sentenceListEl.classList.add("show-en");
    else sentenceListEl.classList.remove("show-en");
    btnShowEn.setAttribute("aria-pressed", on ? "true" : "false");
  }

  // ---------- 設定UI ----------

  function applySettingsToUI() {
    var s = courseState.settings;
    rangePause.value = String(s.pauseSec);
    pauseValue.textContent = String(s.pauseSec);
    rangeRate.value = String(s.rate);
    rateValue.textContent = s.rate.toFixed(1);
    chkSelectedOnly.checked = !!s.selectedOnly;
    applyShowEn();
  }

  function bindSettingsEvents() {
    rangePause.addEventListener("input", function () {
      if (!courseState) return;
      courseState.settings.pauseSec = parseInt(rangePause.value, 10);
      pauseValue.textContent = String(courseState.settings.pauseSec);
    });
    rangePause.addEventListener("change", function () {
      if (!courseState) return;
      saveState();
    });

    rangeRate.addEventListener("input", function () {
      if (!courseState) return;
      courseState.settings.rate = Math.round(parseFloat(rangeRate.value) * 10) / 10;
      rateValue.textContent = courseState.settings.rate.toFixed(1);
      applyRate(); // 再生中の音声にも即時反映
    });
    rangeRate.addEventListener("change", function () {
      if (!courseState) return;
      saveState();
    });

    chkSelectedOnly.addEventListener("change", function () {
      if (!courseState) return;
      courseState.settings.selectedOnly = chkSelectedOnly.checked;
      saveState();
    });

    btnShowEn.addEventListener("click", function () {
      if (!courseState) return;
      courseState.settings.showEn = !courseState.settings.showEn;
      applyShowEn();
      saveState();
    });

    btnSettings.addEventListener("click", function () {
      var open = settingsPanel.hidden;
      settingsPanel.hidden = !open;
      btnSettings.setAttribute("aria-pressed", open ? "true" : "false");
    });
  }

  // ---------- コントロール（早押し対応） ----------

  function goRelative(dir) {
    // dir: -1 = 前へ, +1 = 次へ。再生中は即時割り込みで対象文頭から再生。
    var order = getOrder();
    if (order.indices.length === 0) return;
    var target = (dir > 0) ? nextIndex(currentIndex, order) : prevIndex(currentIndex, order);
    if (target === -1) return; // 非ループで端に到達した場合は何もしない
    if (playing) startPlaybackAt(target);
    else setCurrentIndex(target, true);
  }

  function bindTransportEvents() {
    btnPlay.addEventListener("click", function () {
      unlockAudio();
      if (playing) stopPlayback();
      else startPlaybackAt(currentIndex);
    });
    btnPrev.addEventListener("click", function () {
      unlockAudio();
      goRelative(-1);
    });
    btnNext.addEventListener("click", function () {
      unlockAudio();
      goRelative(1);
    });
    btnRepeat.addEventListener("click", function () {
      unlockAudio();
      startPlaybackAt(currentIndex); // 現在文の頭から再生（停止中でも再生開始）
    });
  }

  // ---------- 教材一覧画面 ----------

  function renderCourseList() {
    dbListCourses().then(function (courses) {
      courseListEl.textContent = "";
      emptyMessage.hidden = courses.length !== 0;
      for (var i = 0; i < courses.length; i++) {
        (function (c) {
          var card = document.createElement("div");
          card.className = "course-card";

          var openBtn = document.createElement("button");
          openBtn.type = "button";
          openBtn.className = "course-open";
          var title = document.createElement("span");
          title.className = "course-title";
          title.textContent = c.title;
          var meta = document.createElement("span");
          meta.className = "course-meta";
          meta.textContent = formatDate(c.created_at) + "・" + c.sentenceCount + "文";
          openBtn.appendChild(title);
          openBtn.appendChild(meta);
          openBtn.addEventListener("click", function () {
            openCourse(c.id);
          });

          var delBtn = document.createElement("button");
          delBtn.type = "button";
          delBtn.className = "course-delete";
          delBtn.textContent = "削除";
          delBtn.addEventListener("click", function () {
            if (!confirm("「" + c.title + "」を削除しますか？\n（音声データと練習状態も削除されます）")) return;
            dbDeleteCourse(c.id).then(function () {
              renderCourseList();
            }).catch(function (err) {
              alert("削除に失敗しました: " + messageOf(err));
            });
          });

          card.appendChild(openBtn);
          card.appendChild(delBtn);
          courseListEl.appendChild(card);
        })(courses[i]);
      }
    }).catch(function (err) {
      alert("教材一覧の読み込みに失敗しました: " + messageOf(err));
    });
  }

  function formatDate(isoText) {
    try {
      var d = new Date(isoText);
      if (isNaN(d.getTime())) return "";
      return d.getFullYear() + "/" + (d.getMonth() + 1) + "/" + d.getDate();
    } catch (e) {
      return "";
    }
  }

  function bindImportEvents() {
    fileInput.addEventListener("change", function () {
      var file = fileInput.files && fileInput.files[0];
      if (!file) return;
      importStatus.hidden = false;
      file.arrayBuffer().then(function (buf) {
        return dbImportZip(buf);
      }).then(function () {
        importStatus.hidden = true;
        fileInput.value = "";
        renderCourseList();
      }).catch(function (err) {
        importStatus.hidden = true;
        fileInput.value = "";
        alert("インポートに失敗しました: " + messageOf(err));
      });
    });
  }

  function maybeDevImport() {
    // 開発検証用: ?devimport=<同一オリジンの相対パス> を指定すると教材ZIPを自動インポートする
    var dev;
    try {
      dev = new URLSearchParams(window.location.search).get("devimport");
    } catch (e) { return; }
    if (!dev) return;
    if (/^[a-z][a-z0-9+.-]*:/i.test(dev) || dev.indexOf("//") === 0) return; // 同一オリジンの相対パスのみ許可
    importStatus.hidden = false;
    fetch(dev).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.arrayBuffer();
    }).then(function (buf) {
      return dbImportZip(buf);
    }).then(function (course) {
      importStatus.hidden = true;
      renderCourseList();
      alert("devimport 成功: " + course.title);
    }).catch(function (err) {
      importStatus.hidden = true;
      alert("devimport 失敗: " + messageOf(err));
    });
  }

  // ---------- 画面遷移 ----------

  function normalizeState(courseId, state) {
    // dbGetState の結果を既定値とマージして正規化する
    var s = state || {};
    var settings = s.settings || {};
    return {
      courseId: courseId,
      selected: Array.isArray(s.selected) ? s.selected.slice() : [],
      lastNo: (typeof s.lastNo === "number") ? s.lastNo : null,
      settings: {
        pauseSec: (typeof settings.pauseSec === "number") ? settings.pauseSec : DEFAULT_SETTINGS.pauseSec,
        rate: (typeof settings.rate === "number") ? settings.rate : DEFAULT_SETTINGS.rate,
        showEn: (typeof settings.showEn === "boolean") ? settings.showEn : DEFAULT_SETTINGS.showEn,
        selectedOnly: (typeof settings.selectedOnly === "boolean") ? settings.selectedOnly : DEFAULT_SETTINGS.selectedOnly
      }
    };
  }

  function openCourse(id) {
    Promise.all([dbGetCourse(id), dbGetState(id)]).then(function (results) {
      currentCourse = results[0];
      courseState = normalizeState(id, results[1]);
      if (!currentCourse || !Array.isArray(currentCourse.sentences) || currentCourse.sentences.length === 0) {
        alert("教材データが不正です。削除して再インポートしてください。");
        currentCourse = null;
        courseState = null;
        return;
      }
      practiceTitle.textContent = currentCourse.title;
      renderSentenceList();
      applySettingsToUI();

      var startIndex = 0;
      if (courseState.lastNo !== null) {
        for (var i = 0; i < currentCourse.sentences.length; i++) {
          if (currentCourse.sentences[i].no === courseState.lastNo) {
            startIndex = i;
            break;
          }
        }
      }
      setCurrentIndex(startIndex, false);

      screenList.hidden = true;
      screenPractice.hidden = false;
    }).catch(function (err) {
      alert("教材を開けませんでした: " + messageOf(err));
    });
  }

  function showListScreen() {
    stopPlayback();
    saveState();
    currentCourse = null;
    courseState = null;
    rowEls = [];
    sentenceListEl.textContent = "";
    settingsPanel.hidden = true;
    btnSettings.setAttribute("aria-pressed", "false");
    screenPractice.hidden = true;
    screenList.hidden = false;
    renderCourseList();
  }

  // ---------- ServiceWorker 登録 ----------

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      window.addEventListener("load", function () {
        navigator.serviceWorker.register("./sw.js").catch(function (err) {
          console.log("ServiceWorker registration failed: " + messageOf(err));
        });
      });
    }
  }

  // ---------- 初期化 ----------

  function init() {
    audio = new Audio();
    audio.preload = "auto";
    try { audio.preservesPitch = true; } catch (e) { /* noop */ }
    try { audio.webkitPreservesPitch = true; } catch (e) { /* noop */ }
    audio.addEventListener("error", function () {
      if (!playing) return;
      console.log("audio element error");
      stopPlayback();
      alert("音声の再生中にエラーが発生しました。");
    });

    bindImportEvents();
    bindTransportEvents();
    bindSettingsEvents();
    btnBack.addEventListener("click", showListScreen);

    renderCourseList();
    maybeDevImport();
    registerServiceWorker();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
