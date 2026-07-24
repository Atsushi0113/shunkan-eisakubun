/*
 * zipread.js — 教材ZIPパッケージの読み取りモジュール（グローバル関数方式・ESモジュール不使用）
 *
 * INTERFACES.md §4 に基づく実装。
 * グローバル: async function readZip(arrayBuffer) -> Map<string arcname, Uint8Array>
 *
 * 処理の流れ:
 *   1. EOCD（End of Central Directory）レコードをファイル末尾から後方探索
 *   2. セントラルディレクトリを走査して各エントリのメタ情報を取得
 *   3. 各エントリのローカルファイルヘッダを読み、データ本体を取り出す
 *      - STORE(0)  : 無圧縮。subarray でそのまま返す
 *      - DEFLATE(8): new DecompressionStream("deflate-raw") + Response で伸長
 *   4. ZIP64・暗号化ZIPは非対応（日本語メッセージの Error を送出）
 *
 * arcname（zip内パス）の検証は呼び出し側（db.js）で行う。
 */

(function () {
  "use strict";

  /** EOCD レコードのシグネチャ */
  const EOCD_SIGNATURE = 0x06054b50;
  /** セントラルディレクトリファイルヘッダのシグネチャ */
  const CENTRAL_SIGNATURE = 0x02014b50;
  /** ローカルファイルヘッダのシグネチャ */
  const LOCAL_SIGNATURE = 0x04034b50;
  /** EOCD レコード固定部のバイト数 */
  const EOCD_MIN_SIZE = 22;
  /** ZIPコメントの最大長（EOCD後方探索の範囲 ≒ 末尾65KB） */
  const MAX_COMMENT_SIZE = 65535;

  /** UTF-8フラグ(bit11)が立っているエントリ名のデコード用 */
  const utf8Decoder = new TextDecoder("utf-8");
  /**
   * UTF-8フラグ無しのエントリ名のデコード用。
   * 本来は CP437 だが TextDecoder が未対応のため latin1 で代用する
   * （本アプリのパッケージは ASCII 名のみなのでどちらでも同一結果）。
   */
  const legacyDecoder = new TextDecoder("latin1");

  /**
   * EOCD レコードの先頭オフセットをファイル末尾から後方探索する。
   * @param {DataView} view ZIP全体の DataView
   * @returns {number} EOCD レコードの先頭オフセット
   * @throws {Error} EOCD が見つからない場合（日本語メッセージ）
   */
  function findEOCD(view) {
    const len = view.byteLength;
    const lowest = Math.max(0, len - EOCD_MIN_SIZE - MAX_COMMENT_SIZE);
    for (let i = len - EOCD_MIN_SIZE; i >= lowest; i--) {
      if (view.getUint32(i, true) === EOCD_SIGNATURE) {
        return i;
      }
    }
    throw new Error(
      "ZIPファイルとして読み込めませんでした（終端レコードが見つかりません）。ファイルが壊れているか、ZIP形式ではない可能性があります。"
    );
  }

  /**
   * DEFLATE(raw) 圧縮データを伸長する。
   * @param {Uint8Array} bytes 圧縮データ
   * @returns {Promise<Uint8Array>} 伸長後のバイト列
   * @throws {Error} DecompressionStream 非対応環境の場合（日本語メッセージ）
   */
  async function inflateRaw(bytes) {
    if (typeof DecompressionStream === "undefined") {
      throw new Error(
        "このブラウザはZIPの伸長機能（DecompressionStream）に対応していません。iOS / Safari を最新版に更新してください。"
      );
    }
    const ds = new DecompressionStream("deflate-raw");
    const stream = new Blob([bytes]).stream().pipeThrough(ds);
    const buf = await new Response(stream).arrayBuffer();
    return new Uint8Array(buf);
  }

  /**
   * ZIPアーカイブを読み取り、arcname → 内容バイト列 の Map を返す。
   * ディレクトリエントリ（名前が "/" で終わるもの）は結果に含めない。
   * @param {ArrayBuffer} arrayBuffer ZIPファイル全体のバイナリ
   * @returns {Promise<Map<string, Uint8Array>>} arcname をキーとする内容の Map
   * @throws {Error} 壊れたZIP・ZIP64・暗号化ZIP・未対応圧縮方式の場合（日本語メッセージ）
   */
  async function readZip(arrayBuffer) {
    if (!(arrayBuffer instanceof ArrayBuffer)) {
      throw new Error("ZIPデータの読み込みに失敗しました（データ形式が不正です）。");
    }
    if (arrayBuffer.byteLength < EOCD_MIN_SIZE) {
      throw new Error("ZIPファイルとして読み込めませんでした（ファイルが小さすぎます）。");
    }

    const data = new Uint8Array(arrayBuffer);
    const view = new DataView(arrayBuffer);

    // 1. EOCD 探索
    const eocd = findEOCD(view);
    const totalEntries = view.getUint16(eocd + 10, true);
    const cdSize = view.getUint32(eocd + 12, true);
    const cdOffset = view.getUint32(eocd + 16, true);

    if (totalEntries === 0xffff || cdSize === 0xffffffff || cdOffset === 0xffffffff) {
      throw new Error("ZIP64形式のZIPファイルには対応していません。");
    }
    if (cdOffset + cdSize > data.length) {
      throw new Error("ZIPファイルが壊れています（セントラルディレクトリの位置が不正です）。");
    }

    // 2. セントラルディレクトリ走査
    const result = new Map();
    let p = cdOffset;
    for (let i = 0; i < totalEntries; i++) {
      if (p + 46 > data.length || view.getUint32(p, true) !== CENTRAL_SIGNATURE) {
        throw new Error("ZIPファイルが壊れています（セントラルディレクトリを読み取れません）。");
      }
      const flags = view.getUint16(p + 8, true);
      const method = view.getUint16(p + 10, true);
      const compSize = view.getUint32(p + 20, true);
      const uncompSize = view.getUint32(p + 24, true);
      const nameLen = view.getUint16(p + 28, true);
      const extraLen = view.getUint16(p + 30, true);
      const commentLen = view.getUint16(p + 32, true);
      const localOffset = view.getUint32(p + 42, true);

      if ((flags & 0x0001) !== 0) {
        throw new Error("暗号化されたZIPファイルには対応していません。");
      }
      if (compSize === 0xffffffff || uncompSize === 0xffffffff || localOffset === 0xffffffff) {
        throw new Error("ZIP64形式のZIPファイルには対応していません。");
      }

      // ファイル名: UTF-8フラグ(bit11)を考慮してデコード
      const nameBytes = data.subarray(p + 46, p + 46 + nameLen);
      const name = ((flags & 0x0800) !== 0 ? utf8Decoder : legacyDecoder).decode(nameBytes);

      p += 46 + nameLen + extraLen + commentLen;

      // ディレクトリエントリはスキップ
      if (name.endsWith("/")) {
        continue;
      }

      // 3. ローカルファイルヘッダからデータ本体の位置を求める
      //    （サイズはセントラルディレクトリの値を使用。bit3=データ記述子対応のため）
      if (localOffset + 30 > data.length || view.getUint32(localOffset, true) !== LOCAL_SIGNATURE) {
        throw new Error("ZIPファイルが壊れています（ローカルヘッダを読み取れません）。");
      }
      const localNameLen = view.getUint16(localOffset + 26, true);
      const localExtraLen = view.getUint16(localOffset + 28, true);
      const dataStart = localOffset + 30 + localNameLen + localExtraLen;
      if (dataStart + compSize > data.length) {
        throw new Error("ZIPファイルが壊れています（データ範囲が不正です）。");
      }
      const rawBytes = data.subarray(dataStart, dataStart + compSize);

      let content;
      if (method === 0) {
        // STORE: 無圧縮。subarray（元バッファのビュー）をそのまま返す
        content = rawBytes;
      } else if (method === 8) {
        // DEFLATE: deflate-raw として伸長
        content = await inflateRaw(rawBytes);
        if (content.length !== uncompSize) {
          throw new Error("ZIPファイルが壊れています（伸長後のサイズが一致しません）。");
        }
      } else {
        throw new Error("未対応の圧縮方式（method=" + method + "）のZIPエントリが含まれています。");
      }

      result.set(name, content);
    }

    return result;
  }

  // グローバル公開（非module・グローバル関数方式）
  globalThis.readZip = readZip;
})();
