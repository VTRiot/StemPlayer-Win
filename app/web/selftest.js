// selftest.js - 窓の中の自己試験 S1-1〜S1-7（M4-B2a）と S2-1〜S2-3（M4-B2b）。
//
// 製品の loader.js・mixer.js をそのまま使い、ミキサーの出口に写し取りの部品（AudioWorklet）をつないで、出た音の数値を見る。
// 音は出さない（写し取りの出力は無音のまま ctx.destination へつなぐだけ）。測り方は tools/probe_webview/web/probe.js（P2。22 項目が通った）と同じ。
//
// 3 つの層（窓なしで試験できるように）:
//   1. 純粋な判定（flatten・readSegments・judge*・aggregate）: 写し取った値から「合格／不合格／測れなかった」を決める。DOM も Web Audio も使わない
//   2. 流れ（runSelfTest(env)）: 部品を env から受け取る。node の試験は模型を渡し、窓は本物を渡す
//   3. 窓の入口（ページの load で bootstrap）: window のあるときだけ動く。node で require したときは動かない
//
// 出口の読み方（計画 §4-2）: 左の値は (n+1)/2^20 × K。K = 各パートの音量 × 2^-(p+1) の和。右は左の 1/32。
// 1 サンプルだけから n を決めず、K が同じで n が 1 ずつ進む区間（segment）として読む。
//
// 項目の value は「違反の数（ずれたサンプル数と、満たさなかった条件の数の合計）」、line は 0。合格は value が 0 のときだけ。
'use strict';

(function (root, factory) {
  if (typeof module === 'object' && module && module.exports) module.exports = factory(root);
  else root.SelfTest = factory(root);
})(typeof self !== 'undefined' ? self : globalThis, function (root) {
  const PARTS = ['vocals', 'drums', 'bass', 'other'];
  const VERDICT = Object.freeze({ PASS: '合格', FAIL: '不合格', UNMEASURED: '測れなかった' });
  const ITEM_IDS = ['S1-1', 'S1-2', 'S1-3', 'S1-4', 'S1-5', 'S1-6', 'S1-7', 'S2-1', 'S2-2', 'S2-3'];
  const CHUNK = 128; // Web Audio の 1 回の処理の長さ（規格の定数）。写し取りの部品が 1 回に渡す数
  const DETAIL_MAX = 400; // 結果 1 件の説明の長さの上限（POST の上限 65536 バイトに収めるため）
  const BREAKS_PER_CAPTURE_MAX = 8; // 欠けの記録: 写し取り 1 件あたりの上限（先頭から）
  const STAMP_REPEAT_RUN_MAX = 4;   // 【仮置き】時刻の印が古いまま続いてよい断片の数 k の上限（実機で k=1・2 を確認。見直しの合図: 実機で k>=3 が出たとき）
  const BREAK_CAPTURES_MAX = 40;   // 欠けの記録: info.capture_breaks 全体の件数の上限（超えた分は capture_breaks_dropped に数だけ）

  // 数字。config/default.toml の [selftest_web] と同じ値（JS は toml を読めない。tests/test_selftest_web.py が突き合わせる）
  const DEFAULTS = Object.freeze({
    settleSec: 0.2,          // 一時停止・音量の変更が効いて落ち着くまでの待ち
    startCaptureSec: 0.5,    // S1-1: 再生を始めてから写し取る長さ
    captureSec: 0.3,         // 再開・シークの後に写し取る長さ
    gainStageSec: 0.15,      // S1-2: 音量の 1 段を保つ長さ
    pauseWaitSec: 0.4,       // S1-3: 一時停止してから「今の位置」を 1 回目に読むまで
    pauseRecheckSec: 0.3,    // S1-3: そこから 2 回目に読むまで
    seekWaitSec: 0.15,       // S1-6: 一時停止のままシークして、再生を始めるまで
    minRunSec: 0.1,          // 区間として読むのに要る最短の長さ
    minSilentSec: 0.1,       // S1-6: シークの後・再生の前の無音の最短
    minPausedSilentSec: 0.5, // S1-3: 止めている間の無音の最短
    endWaitSec: 3,           // S1-7: 終わりの知らせを待つ上限
    endPollSec: 0.05,        // S1-7: 終わりの知らせを見る間隔
    endTailSec: 0.2,         // S1-7: 終わりの知らせの後も写し取る長さ
    minEndTailSec: 0.1,      // S1-7: 終わりの後の無音の最短
    endLeadSec: 1,           // S1-7: 終わりのこの秒数前へシークする
    itemTimeoutSec: 60,      // 1 項目の上限（超えたら「測れなかった」にして残りも止める）
    ctxResumeWaitSec: 3,     // 文脈が動き出すのを待つ上限
    seekPlayTargets: [12345, 44100, 441001],   // S1-5 のシーク先（計画 §4-2）
    seekPausedTargets: [1, 100003, 700000],    // S1-6 のシーク先（計画 §4-2）
    s2Tolerance: 0.000001,   // S2-2: 出口と元の曲の最大の差の許容（計画 §5）
    s2ShiftFloor: 0.01,      // S2-3: 1 サンプルずらしたときの最大の差の下限（計画 §5）
    s2MarginSec: 0.5,        // S2-2: 比べる区間のほかに写し取る余裕
    rampScale: 1048576,      // 2^20
    rightDiv: 32,
    sampleRate: 44100,
  });

  // S1-2 の音量の 7 段（計画 §4-2）。全部 1／1 本だけ 1 が 4 通り／ボーカルだけ 0.5 で残りは 1／全部 1
  const ALL = [1, 1, 1, 1];
  const STAGES = [ALL, [1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1], [0.5, 1, 1, 1], ALL];
  const SINGLES = PARTS.map((_, p) => PARTS.map((__, q) => (p === q ? 1 : 0)));

  function kOf(gains) { return gains.reduce((a, g, p) => a + g * Math.pow(2, -(p + 1)), 0); }
  // K の候補（大きい順）。段の K と、1 本だけの K。どの K で鳴っているかを見分けるのに使う
  const CANDS = Array.from(new Set(STAGES.concat(SINGLES).map(kOf))).sort((a, b) => b - a);

  // ---------------------------------------------------------------- 1. 純粋な判定

  // 写し取りの部品が返した断片 [{f, n, L, R}] を、1 本の並びにする
  function flatten(chunks) {
    const list = Array.isArray(chunks) ? chunks : [];
    const total = list.length * CHUNK;
    const L = new Float32Array(total);
    const R = new Float32Array(total);
    let frameBreaks = 0;
    const breaks = []; // 欠けの中身（先頭から BREAKS_PER_CAPTURE_MAX 個まで）。判定には使わない
    const stampRepeats = []; // 時刻の印が 1 回だけ古いままだった断片（欠けに数えない）。{index, f, p}
    let minInputChannels = list.length ? 99 : 0;
    let prevF = null; // 1 つ前の断片の「あるべき位置」（印の重なりを直したあとの値）
    let runLeft = 0; // 印の重なりの続きの残り個数
    let runStart = 0;
    for (let c = 0; c < list.length; c++) {
      L.set(list[c].L, c * CHUNK);
      R.set(list[c].R, c * CHUNK);
      let effF = list[c].f;
      if (runLeft === 0) {
        const k = stampRepeatRun(list, c);
        if (k > 0) {
          // 印の重なり（1 回の出来事で 1 件）。{index, f, p, run}
          runLeft = k;
          runStart = c;
          stampRepeats.push({ index: c, f: list[c].f, p: list[c].p, run: k });
        }
      }
      if (runLeft > 0) {
        // 印の重なり: c..c+k-1 の f が c-1 と同じ。音のデータは順番どおり並べ、位置は c-1 の f + CHUNK×1, ×2 … とする
        effF = list[runStart - 1].f + CHUNK * (c - runStart + 1);
        runLeft--;
      } else if (c > 0 && list[c].f !== prevF + CHUNK) {
        frameBreaks++;
        if (breaks.length < BREAKS_PER_CAPTURE_MAX) {
          const b = { index: c, prev_f: list[c - 1].f, f: list[c].f, delta: list[c].f - list[c - 1].f };
          // process の通し番号 p（写し取りの部品が付ける）。f が飛んでも p が 1 ずつなら「処理は回ったが時計が飛んだ」、p も飛ぶなら「処理が抜けた」
          if (list[c].p !== undefined && list[c - 1].p !== undefined) { b.prev_p = list[c - 1].p; b.p = list[c].p; }
          breaks.push(b);
        }
      }
      prevF = effF;
      if (list[c].n < minInputChannels) minInputChannels = list[c].n;
    }
    return { L, R, firstFrame: list.length ? list[0].f : null, firstP: list.length && list[0].p !== undefined ? list[0].p : null,
             frameBreaks, breaks, stampRepeats, chunkCount: list.length, minInputChannels };
  }

  // 断片 c から始まる「印の重なり」の続きの個数 k を返す（無ければ 0）。条件は全部:
  // (a) c..c+k-1 の f がすべて c-1 の f と同じ (b) 1 <= k <= STAMP_REPEAT_RUN_MAX (c) c+k の f が c-1 の f + CHUNK*(k+1)
  // (d) c-1 から c+k までの p がすべて整数で 1 ずつ進む
  function stampRepeatRun(list, c) {
    if (c < 1) return 0;
    const a = list[c - 1];
    if (c >= 2 && list[c - 2].f === a.f) return 0; // c-1 自身が古い印なら、c-1 を起点にした形ではない（数え直しで別の形に化けるのを防ぐ）
    let k = 0;
    while (c + k < list.length && list[c + k].f === a.f) {
      k++;
      if (k > STAMP_REPEAT_RUN_MAX) return 0;
    }
    if (k === 0 || c + k >= list.length) return 0;
    if (list[c + k].f !== a.f + CHUNK * (k + 1)) return 0;
    if (!Number.isInteger(a.p)) return 0;
    for (let j = 0; j <= k; j++) {
      const p = list[c + j].p;
      if (!Number.isInteger(p) || p !== a.p + j + 1) return 0;
    }
    return k;
  }

  // 写し取り自体が信用できないときの理由（あれば「測れなかった」）。無ければ null
  function captureProblem(flat) {
    if (!flat || !flat.chunkCount || !flat.L.length) return '写し取りが空（処理が回っていない）';
    if (flat.frameBreaks > 0) return '写し取りに欠け（断片の番号が飛んだ）が ' + flat.frameBreaks + ' 回';
    if (flat.minInputChannels < 2) return '写し取りの入力が 2 チャンネルに満たない';
    return null;
  }

  // 値を「K と番号 n が 1 ずつ進む区間」に分ける。K=0 は無音（左右とも 0）、K=-1 は説明の付かない値。
  // 返り: { segs: [{K, first(区間の最初の n), len, at(写し取りの中の位置)}], badR(右が左の 1/32 でない数), unexplained, samples }
  function readSegments(flat, cands, rampScale, rightDiv) {
    const L = flat.L;
    const R = flat.R;
    const n = L.length;
    const scale = rampScale || DEFAULTS.rampScale;
    const div = rightDiv || DEFAULTS.rightDiv;
    const list = cands || CANDS;
    const idxFor = (v, K) => v / K * scale - 1;
    const segs = [];
    let cur = null;
    let badR = 0;
    let unexplained = 0;
    for (let j = 0; j < n; j++) {
      const v = L[j];
      if (v === 0 && R[j] === 0) {
        if (cur && cur.K === 0) cur.len++;
        else { cur = { K: 0, first: null, len: 1, at: j }; segs.push(cur); }
        continue;
      }
      if (R[j] * div !== v) badR++;
      if (cur && cur.K > 0 && idxFor(v, cur.K) === cur.first + cur.len) { cur.len++; continue; }
      let found = null;
      for (const K of list) {
        const i = idxFor(v, K);
        if (!Number.isInteger(i) || i < 0) continue;
        let ok = true;
        for (let d = 1; d <= 3 && j + d < n; d++) {
          if (L[j + d] === 0) break;
          if (idxFor(L[j + d], K) !== i + d) { ok = false; break; }
        }
        if (ok) { found = { K, first: i, len: 1, at: j }; break; }
      }
      if (found) { cur = found; segs.push(cur); }
      else {
        unexplained++;
        if (cur && cur.K === -1) cur.len++;
        else { cur = { K: -1, first: null, len: 1, at: j }; segs.push(cur); }
      }
    }
    return { segs, badR, unexplained, samples: n };
  }

  // 1 件の判定の形。dev = 違反の数。0 なら ok
  const fin = (dev, notes) => ({ status: dev === 0 ? 'ok' : 'fail', dev, notes });
  const unmeasured = (why) => ({ status: 'unmeasured', dev: null, notes: [why] });
  const sec2n = (sec, rate) => Math.ceil(sec * rate);

  // 共通の準備。写し取りが信用できなければ { early } を返す
  function prepare(flat, o) {
    const why = captureProblem(flat);
    if (why) return { early: unmeasured(why) };
    const r = readSegments(flat, o.cands, o.rampScale, o.rightDiv);
    const notes = [];
    let dev = r.badR + r.unexplained;
    if (r.badR) notes.push('右が左の 1/32 でない ' + r.badR + ' 個（左右の入れ替わり）');
    if (r.unexplained) notes.push('説明の付かない値 ' + r.unexplained + ' 個');
    return { r, notes, dev };
  }

  function checkRamp(seg, expectedN, expectedK, minRun, st, label) {
    if (seg.K < 0) { st.dev += 1; st.notes.push(label + 'が説明の付かない値'); return; }
    const d = Math.abs(seg.first - expectedN);
    if (d) { st.dev += d; st.notes.push(label + 'の最初の番号 ' + seg.first + '（狙い ' + expectedN + '、差 ' + (seg.first - expectedN) + '）'); }
    if (seg.K !== expectedK) { st.dev += 1; st.notes.push(label + 'の K ' + seg.K + '（狙い ' + expectedK + '）'); }
    if (seg.len < minRun) { st.dev += 1; st.notes.push(label + 'の長さ ' + seg.len + ' が短い（' + minRun + ' 未満）'); }
  }

  // 無音のあと、1 本の区間で最初に出る番号が狙いどおりか。S1-1・S1-4・S1-6 で使う
  //   o: { expectedN, expectedK, minRun, minLeadSilence?, posAfterSeek?: {actual, expected}, cands, rampScale, rightDiv }
  function judgeStart(flat, o) {
    const p = prepare(flat, o);
    if (p.early) return p.early;
    const st = { dev: p.dev, notes: p.notes };
    const segs = p.r.segs;
    const lead = segs.length && segs[0].K === 0 ? segs[0].len : 0;
    const rs = lead ? segs.slice(1) : segs;
    if (o.minLeadSilence && lead < o.minLeadSilence) { st.dev += 1; st.notes.push('再生の前の無音 ' + lead + ' が短い（' + o.minLeadSilence + ' 未満）'); }
    if (o.posAfterSeek && o.posAfterSeek.actual !== o.posAfterSeek.expected) {
      st.dev += Math.abs(o.posAfterSeek.actual - o.posAfterSeek.expected) || 1;
      st.notes.push('シーク直後の「今の位置」 ' + o.posAfterSeek.actual + '（狙い ' + o.posAfterSeek.expected + '）');
    }
    if (!rs.length) { st.dev += 1; st.notes.push('音が出ていない'); return fin(st.dev, st.notes); }
    checkRamp(rs[0], o.expectedN, o.expectedK, o.minRun, st, '最初の区間');
    if (rs.length > 1) { st.dev += rs.length - 1; st.notes.push('途切れ・飛び（区間が ' + rs.length + ' 個に割れた）'); }
    return fin(st.dev, st.notes);
  }

  // 再生したままシーク: 古い区間のあと、隙間なく新しい区間が狙いの番号から始まる。S1-5 で使う
  function judgeSeekPlaying(flat, o) {
    const p = prepare(flat, o);
    if (p.early) return p.early;
    const st = { dev: p.dev, notes: p.notes };
    const segs = p.r.segs;
    const ramps = segs.filter((s) => s.K !== 0);
    const gaps = segs.length - ramps.length;
    if (gaps) { st.dev += gaps; st.notes.push('切り替えの隙間（無音）が ' + gaps + ' 個'); }
    if (!ramps.length) { st.dev += 1; st.notes.push('音が出ていない'); return fin(st.dev, st.notes); }
    if (ramps.length !== 2) { st.dev += Math.abs(ramps.length - 2); st.notes.push('区間が ' + ramps.length + ' 個（古い区間と新しい区間の 2 個のはず）'); }
    checkRamp(ramps[ramps.length - 1], o.expectedN, o.expectedK, o.minRun, st, '新しい区間');
    return fin(st.dev, st.notes);
  }

  // S1-2: 音量を替えても、段ごとに K が狙いで、境目で n が 1 ずつ進む（途切れも戻りも無い）
  //   o: { expectedKs, cands, ... }
  function judgeGains(flat, o) {
    const p = prepare(flat, o);
    if (p.early) return p.early;
    const st = { dev: p.dev, notes: p.notes };
    const segs = p.r.segs;
    const gaps = segs.filter((s) => s.K === 0).length;
    if (gaps) { st.dev += gaps; st.notes.push('無音が ' + gaps + ' 個'); }
    const ramps = segs.filter((s) => s.K > 0);
    if (!ramps.length) { st.dev += 1; st.notes.push('音が出ていない'); return fin(st.dev, st.notes); }
    if (ramps.length !== o.expectedKs.length) {
      st.dev += Math.abs(ramps.length - o.expectedKs.length);
      st.notes.push('区間が ' + ramps.length + ' 個（段は ' + o.expectedKs.length + '）');
    }
    for (let i = 0; i < Math.min(ramps.length, o.expectedKs.length); i++) {
      if (ramps[i].K !== o.expectedKs[i]) { st.dev += 1; st.notes.push((i + 1) + ' 段目の K ' + ramps[i].K + '（狙い ' + o.expectedKs[i] + '）'); }
      if (i > 0) {
        const want = ramps[i - 1].first + ramps[i - 1].len;
        const d = Math.abs(ramps[i].first - want);
        if (d) { st.dev += d; st.notes.push((i + 1) + ' 段目の境目で番号が ' + (ramps[i].first - want) + ' ずれた（途切れか戻り）'); }
      }
    }
    return fin(st.dev, st.notes);
  }

  // S1-3: 一時停止。止めている間は出口が 0 のまま、「今の位置」が変わらず、最後に出た番号 + 1 と同じ
  //   o: { posA, posB, minTail, ... }
  function judgePause(flat, o) {
    const p = prepare(flat, o);
    if (p.early) return p.early;
    const st = { dev: p.dev, notes: p.notes };
    const segs = p.r.segs;
    const ramps = segs.filter((s) => s.K !== 0);
    const silent = segs.filter((s) => s.K === 0);
    if (!ramps.length) { st.dev += 1; st.notes.push('止める前の音が写っていない'); return fin(st.dev, st.notes); }
    if (ramps.length > 1) { st.dev += ramps.length - 1; st.notes.push('止める前の音が ' + ramps.length + ' 個に割れた'); }
    const tail = segs[segs.length - 1];
    if (tail.K !== 0) { st.dev += 1; st.notes.push('止めても鳴り続けた'); }
    else if (tail.len < o.minTail) { st.dev += 1; st.notes.push('止めている間の無音 ' + tail.len + ' が短い（' + o.minTail + ' 未満）'); }
    if (silent.length > 1) { st.dev += silent.length - 1; st.notes.push('止める前に無音が混じった'); }
    const last = ramps[ramps.length - 1];
    if (last.K > 0) {
      const lastN = last.first + last.len - 1;
      const d = Math.abs(o.posA - (lastN + 1));
      if (d) { st.dev += d; st.notes.push('「今の位置」 ' + o.posA + '（最後の番号 ' + lastN + ' + 1 = ' + (lastN + 1) + '、差 ' + (o.posA - lastN - 1) + '）'); }
    } else { st.dev += 1; st.notes.push('最後の区間が説明の付かない値'); }
    const moved = Math.abs(o.posB - o.posA);
    if (moved) { st.dev += moved; st.notes.push('止めている間に「今の位置」が ' + (o.posB - o.posA) + ' 動いた'); }
    return fin(st.dev, st.notes);
  }

  // S1-7: 終わりの手前から終わりまで再生。最後に出た番号が最後のサンプル、その後は無音で、位置 0・停止
  //   o: { expectedN(始めの番号), expectedK, lastN(最後のサンプルの番号), pos, state, minRun, minTail, ... }
  function judgeEnd(flat, o) {
    const p = prepare(flat, o);
    if (p.early) return p.early;
    const st = { dev: p.dev, notes: p.notes };
    const segs = p.r.segs;
    const lead = segs.length && segs[0].K === 0 ? 1 : 0;
    const rs = segs.slice(lead);
    const ramps = rs.filter((s) => s.K !== 0);
    if (!ramps.length) { st.dev += 1; st.notes.push('音が出ていない'); return fin(st.dev, st.notes); }
    if (ramps.length !== 1) { st.dev += Math.abs(ramps.length - 1); st.notes.push('区間が ' + ramps.length + ' 個（途切れ・飛び）'); }
    const r0 = ramps[0];
    checkRamp(r0, o.expectedN, o.expectedK, o.minRun, st, '再生の区間');
    if (r0.K > 0) {
      const lastN = r0.first + r0.len - 1;
      const d = Math.abs(lastN - o.lastN);
      if (d) { st.dev += d; st.notes.push('最後に出た番号 ' + lastN + '（狙い ' + o.lastN + '、差 ' + (lastN - o.lastN) + '）'); }
    }
    const tail = segs[segs.length - 1];
    if (tail.K !== 0) { st.dev += 1; st.notes.push('終わりの後も鳴り続けた'); }
    else if (tail.len < o.minTail) { st.dev += 1; st.notes.push('終わりの後の無音 ' + tail.len + ' が短い（' + o.minTail + ' 未満）'); }
    if (o.pos !== 0) { st.dev += 1; st.notes.push('終わりの後の「今の位置」 ' + o.pos + '（狙い 0）'); }
    if (o.state !== 'stopped') { st.dev += 1; st.notes.push('終わりの後の状態 ' + o.state + '（狙い stopped）'); }
    return fin(st.dev, st.notes);
  }

  // 場合（4 本同時・1 本ずつ・シーク先ごと）をまとめて 1 項目の結果にする。
  // 1 つでも「不合格」があれば不合格。無くて「測れなかった」があれば測れなかった。全部 ok のときだけ合格
  function aggregate(id, cases) {
    const clip = (s) => (s.length > DETAIL_MAX ? s.slice(0, DETAIL_MAX - 1) + '…' : s);
    if (!cases.length) return { id, verdict: VERDICT.UNMEASURED, value: null, line: 0, detail: '場合が 1 つも無い' };
    const failed = cases.filter((c) => c.res.status === 'fail');
    const unm = cases.filter((c) => c.res.status === 'unmeasured');
    const text = (c) => c.label + ': ' + c.res.notes.join('、');
    if (failed.length) {
      return { id, verdict: VERDICT.FAIL, value: cases.reduce((a, c) => a + (c.res.dev || 0), 0), line: 0,
               detail: clip(failed.map(text).concat(unm.map(text)).join(' ／ ')) };
    }
    if (unm.length) {
      return { id, verdict: VERDICT.UNMEASURED, value: null, line: 0, detail: clip(unm.map(text).join(' ／ ')) };
    }
    return { id, verdict: VERDICT.PASS, value: 0, line: 0, detail: cases.length + ' 件すべて合格（' + cases.map((c) => c.label).join('・') + '）' };
  }

  function unmeasuredItem(id, why) { return { id, verdict: VERDICT.UNMEASURED, value: null, line: null, detail: why }; }

  // 写し取りの部品の本体（AudioWorklet の中で動く文）。tools/probe_webview/web/capture.js と同じ。
  // 窓では Blob にして読み込む（app/web に別のファイルを足さずに済ませる）。node の試験は、これを模型の中で動かす
  const CAPTURE_PROCESSOR_NAME = 'capture-processor';
  const CAPTURE_SOURCE = [
    'class CaptureProcessor extends AudioWorkletProcessor {',
    '  constructor() {',
    '    super();',
    '    this.armed = false;',
    '    this.chunks = [];',
    '    this.calls = 0;', // process が呼ばれた通し番号（構えていない間も数える）
    '    this.port.onmessage = (e) => {',
    "      if (e.data === 'arm') { this.chunks = []; this.armed = true; }",
    "      else if (e.data === 'disarm') { this.armed = false; this.port.postMessage({ chunks: this.chunks }); this.chunks = []; }",
    '    };',
    '  }',
    '  process(inputs) {',
    '    const p = this.calls++;',
    '    if (this.armed) {',
    '      const inp = inputs[0];',
    '      const n = inp.length;',
    '      const L = n > 0 ? inp[0].slice(0) : new Float32Array(128);',
    '      const R = n > 1 ? inp[1].slice(0) : new Float32Array(128);',
    '      this.chunks.push({ f: currentFrame, n, L, R, p });',
    '    }',
    '    return true;',
    '  }',
    '}',
    "registerProcessor('" + CAPTURE_PROCESSOR_NAME + "', CaptureProcessor);",
  ].join('\n');

  // ---------------------------------------------------------------- 2. 流れ

  class TimeoutError extends Error { constructor(m) { super(m); this.name = 'TimeoutError'; } }
  class HaltError extends Error { constructor() { super('止められた'); this.name = 'HaltError'; } }

  // 項目の流れの道具箱 t: { cfg, info, mixer, ctx, capture, frames, rate, ramp, div, sleep(sec), cands, flags }
  const rateOf = (t) => t.rate;
  const nOf = (t, sec) => sec2n(sec, rateOf(t));
  const judgeOpts = (t, extra) => Object.assign({ cands: CANDS, rampScale: t.ramp, rightDiv: t.div, minRun: nOf(t, t.cfg.minRunSec) }, extra);

  function setGains(t, gains) { for (let p = 0; p < PARTS.length; p++) t.mixer.setGain(p, gains[p]); }

  async function toPlaying(t) {
    if (t.mixer.state !== 'playing') { t.mixer.play(); await t.sleep(t.cfg.settleSec); }
  }
  async function toPaused(t) {
    await toPlaying(t);
    t.mixer.pause();
    await t.sleep(t.cfg.settleSec);
  }

  // 写し取りを構えて action を実行し、止めて値の並びにして返す。action が投げても写し取りは止める
  //   name: 測定の名前（欠けの記録に付ける。無ければ null）
  async function grab(t, action, name) {
    t.capture.arm();
    let out;
    try { out = await action(); } finally { t.lastChunks = await t.capture.disarm(); }
    const flat = flatten(t.lastChunks);
    noteBreaks(t, flat, name);
    return { flat, out };
  }

  // 欠けのあった写し取りを info.capture_breaks に 1 件足す（判定には関わらない）。上限を超えたら数だけ capture_breaks_dropped へ
  function noteBreaks(t, flat, name) {
    if (!t.outInfo) return;
    // 印の重なり（欠けに数えなかったもの）は info.capture_stamp_repeats へ 1 件ずつ。上限は欠けと同じ件数
    if (!Array.isArray(t.outInfo.capture_stamp_repeats)) t.outInfo.capture_stamp_repeats = [];
    for (const r of (flat.stampRepeats || [])) {
      if (t.outInfo.capture_stamp_repeats.length >= BREAK_CAPTURES_MAX) {
        t.outInfo.capture_stamp_repeats_dropped = (t.outInfo.capture_stamp_repeats_dropped || 0) + 1;
      } else {
        t.outInfo.capture_stamp_repeats.push({ item: t.itemId || null, name: name || null, index: r.index, f: r.f, p: r.p, run: r.run });
      }
    }
    if (!flat.frameBreaks) return;
    if (!Array.isArray(t.outInfo.capture_breaks)) t.outInfo.capture_breaks = [];
    if (t.outInfo.capture_breaks.length >= BREAK_CAPTURES_MAX) {
      t.outInfo.capture_breaks_dropped = (t.outInfo.capture_breaks_dropped || 0) + 1;
      return;
    }
    t.outInfo.capture_breaks.push({ item: t.itemId || null, name: name || null, chunks: flat.chunkCount, first_f: flat.firstFrame,
      first_p: flat.firstP, break_count: flat.frameBreaks, breaks: flat.breaks });
  }

  const GAIN_CASES = [{ label: '4本同時', gains: ALL }].concat(PARTS.map((n, p) => ({ label: n + '単独', gains: SINGLES[p] })));

  async function runS11(t) {
    t.mixer.stop();
    setGains(t, ALL);
    const { flat } = await grab(t, async () => { t.mixer.play(); await t.sleep(t.cfg.startCaptureSec); }, '停止から再生');
    const res = judgeStart(flat, judgeOpts(t, { expectedN: 0, expectedK: kOf(ALL) }));
    return aggregate('S1-1', [{ label: '停止から再生', res }]);
  }

  async function runS12(t) {
    await toPlaying(t);
    setGains(t, STAGES[0]);
    const { flat } = await grab(t, async () => {
      for (const s of STAGES) { setGains(t, s); await t.sleep(t.cfg.gainStageSec); }
    }, '音量 7 段');
    const res = judgeGains(flat, judgeOpts(t, { expectedKs: STAGES.map(kOf) }));
    return aggregate('S1-2', [{ label: '音量 7 段', res }]);
  }

  async function runS13(t) {
    await toPlaying(t);
    setGains(t, ALL);
    await t.sleep(t.cfg.settleSec);
    const { flat, out } = await grab(t, async () => {
      t.mixer.pause();
      await t.sleep(t.cfg.pauseWaitSec);
      const posA = t.mixer.positionFrames();
      await t.sleep(t.cfg.pauseRecheckSec);
      return { posA, posB: t.mixer.positionFrames() };
    }, '一時停止');
    const res = judgePause(flat, judgeOpts(t, { posA: out.posA, posB: out.posB, minTail: nOf(t, t.cfg.minPausedSilentSec) }));
    return aggregate('S1-3', [{ label: '一時停止', res }]);
  }

  async function runS14(t) {
    const cases = [];
    for (const c of GAIN_CASES) {
      await toPaused(t);
      setGains(t, c.gains);
      const pos = t.mixer.positionFrames();
      const { flat } = await grab(t, async () => { t.mixer.play(); await t.sleep(t.cfg.captureSec); }, c.label);
      cases.push({ label: c.label + '（位置 ' + pos + '）', res: judgeStart(flat, judgeOpts(t, { expectedN: pos, expectedK: kOf(c.gains) })) });
    }
    return aggregate('S1-4', cases);
  }

  async function runS15(t) {
    const cases = [];
    for (const target of t.cfg.seekPlayTargets) {
      for (const c of GAIN_CASES) {
        await toPlaying(t);
        setGains(t, c.gains);
        await t.sleep(t.cfg.settleSec);
        const { flat } = await grab(t, async () => { t.mixer.seek(target); await t.sleep(t.cfg.captureSec); }, c.label + '→' + target);
        cases.push({ label: c.label + '→' + target, res: judgeSeekPlaying(flat, judgeOpts(t, { expectedN: target, expectedK: kOf(c.gains) })) });
      }
    }
    return aggregate('S1-5', cases);
  }

  async function runS16(t) {
    const cases = [];
    for (const target of t.cfg.seekPausedTargets) {
      for (const c of GAIN_CASES) {
        await toPaused(t);
        setGains(t, c.gains);
        const g = await grab(t, async () => {
          t.mixer.seek(target);
          await t.sleep(t.cfg.seekWaitSec);
          const posAfter = t.mixer.positionFrames();
          t.mixer.play();
          await t.sleep(t.cfg.captureSec);
          return posAfter;
        }, c.label + '→' + target);
        cases.push({ label: c.label + '→' + target, res: judgeStart(g.flat, judgeOpts(t, {
          expectedN: target, expectedK: kOf(c.gains), minLeadSilence: nOf(t, t.cfg.minSilentSec),
          posAfterSeek: { actual: g.out, expected: target } })) });
      }
    }
    return aggregate('S1-6', cases);
  }

  async function runS17(t) {
    await toPaused(t);
    setGains(t, ALL);
    const startN = Math.max(0, t.frames - nOf(t, t.cfg.endLeadSec));
    t.mixer.seek(startN);
    t.flags.ended = false;
    let waited = false;
    const { flat } = await grab(t, async () => {
      t.mixer.play();
      for (let w = 0; w < t.cfg.endWaitSec; w += t.cfg.endPollSec) {
        await t.sleep(t.cfg.endPollSec);
        if (t.flags.ended) { waited = true; break; }
      }
      if (!waited) throw new TimeoutError('終わりの知らせが ' + t.cfg.endWaitSec + ' 秒待っても来なかった');
      await t.sleep(t.cfg.endTailSec);
    }, '終わりの 1 秒前から終わりまで');
    const res = judgeEnd(flat, judgeOpts(t, { expectedN: startN, expectedK: kOf(ALL), lastN: t.frames - 1,
      pos: t.mixer.positionFrames(), state: t.mixer.state, minTail: nOf(t, t.cfg.minEndTailSec) }));
    return aggregate('S1-7', [{ label: '終わりの 1 秒前から終わりまで', res }]);
  }

  // ---------------------------------------------------------------- S2（M4-B2b）: 指定の曲を分離した 4 本を、製品の部品のまま足し戻す
  //
  // S2-1: 読み込んだ数値が、Python が WAV から読んだ抜き取り（info.real[名前].samples）と全部一致（ずれ 0・line 0）
  // S2-2: 4 本を全部最大で、info.cut_start から cut_frames 鳴らした出口が、元の曲（mix_cut.wav）の同じ区間と最大の差 s2Tolerance 以内
  // S2-3: 同じ出口と、元の曲の側だけ 1 サンプルずらした（前後の 2 通り）ものを比べると、どちらも差が s2ShiftFloor を超える
  // 合格に化けさせない: 比べる相手が無い・無音・写し取りが足りない・読み込みの失敗は「測れなかった」か「不合格」。差が NaN なら不合格。

  class UnmeasuredError extends Error { constructor(m) { super(m); this.name = 'UnmeasuredError'; } }

  const s2Item = (id, verdict, value, line, detail) => ({ id, verdict, value, line, detail: detail.length > DETAIL_MAX ? detail.slice(0, DETAIL_MAX - 1) + '…' : detail });
  const fmtNum = (x) => (Number.isFinite(x) ? Number(x.toPrecision(4)).toString() : String(x));

  // 抜き取りの照合（純粋）。loaded: { buffer, frames }、real: info.real。返り: 判定（{status, dev, notes}）と数
  function judgeSamples(loaded, real, parts) {
    if (!real || typeof real !== 'object') return { res: unmeasured('抜き取り（info.real）が届いていない'), checked: 0 };
    let dev = 0;
    let checked = 0;
    const notes = [];
    for (let p = 0; p < parts.length; p++) {
      const e = real[parts[p]];
      if (!e) return { res: unmeasured(parts[p] + ' の抜き取りが無い'), checked };
      if (e.error) return { res: unmeasured(parts[p] + ' の抜き取りを Python が作れなかった: ' + e.error), checked };
      if (!Array.isArray(e.samples) || !e.samples.length) return { res: unmeasured(parts[p] + ' の抜き取りが空'), checked };
      if (e.frames !== loaded.frames) { dev += 1; notes.push(parts[p] + ' の長さ ' + loaded.frames + '（Python は ' + e.frames + '）'); }
      const L = loaded.buffer.getChannelData(2 * p);
      const R = loaded.buffer.getChannelData(2 * p + 1);
      for (const s of e.samples) {
        if (!Number.isInteger(s.i) || s.i < 0 || s.i >= loaded.frames) { dev += 1; notes.push(parts[p] + ' の位置 ' + s.i + ' が曲の外'); continue; }
        checked++;
        if (L[s.i] !== s.l || R[s.i] !== s.r) {
          dev += 1;
          if (notes.length < 4) notes.push(parts[p] + ' の ' + s.i + ' 番: 左 ' + L[s.i] + '（Python ' + s.l + '）・右 ' + R[s.i] + '（Python ' + s.r + '）');
        }
      }
    }
    return { res: fin(dev, notes), checked };
  }

  // 出口 flat と元の曲 ref（parseWav の返り）の、ずらし shift での最大の差。出口の start + i と ref の i + shift を比べる
  function cmpShift(flat, ref, start, shift) {
    const len = ref.frames;
    let max = 0;
    let bad = 0;
    let n = 0;
    for (let i = 0; i < len; i++) {
      const ri = i + shift;
      if (ri < 0 || ri >= len) continue;
      const oi = start + i;
      const dl = Math.abs(flat.L[oi] - ref.samples[2 * ri]);
      const dr = Math.abs(flat.R[oi] - ref.samples[2 * ri + 1]);
      for (const d of [dl, dr]) {
        if (!Number.isFinite(d)) { bad++; continue; }
        if (d > max) max = d;
      }
      n++;
    }
    return { max, bad, n };
  }

  // 出口の位置合わせと比較（純粋）。出口の最初の音のある所を、元の曲の最初の音のある所に合わせる。
  // 位置が 1 サンプルずれていれば、その合わせ方でも差が大きく出る（最初の音のある所がずれるため）。
  // 返り: { kind: 'unmeasured'|'fail'|'ok', why?, start, d0, dPlus, dMinus }
  function measureCut(flat, ref) {
    const why = captureProblem(flat);
    if (why) return { kind: 'unmeasured', why };
    if (!ref || !ref.frames || !ref.samples) return { kind: 'unmeasured', why: '元の曲が空' };
    const firstNZ = (get, n) => { for (let i = 0; i < n; i++) if (get(i, 0) !== 0 || get(i, 1) !== 0) return i; return -1; };
    const refFirst = firstNZ((i, c) => ref.samples[2 * i + c], ref.frames);
    if (refFirst < 0) return { kind: 'unmeasured', why: '元の曲の比べる区間がすべて無音（位置を合わせられない）' };
    const outFirst = firstNZ((i, c) => (c === 0 ? flat.L[i] : flat.R[i]), flat.L.length);
    if (outFirst < 0) return { kind: 'fail', why: '音が出ていない（写し取りがすべて 0）' };
    const start = outFirst - refFirst;
    if (start < 0) return { kind: 'fail', why: '出口の最初の音が、元の曲の最初の音より ' + (-start) + ' サンプル早い（頭が欠けた）' };
    if (start + ref.frames > flat.L.length) {
      return { kind: 'unmeasured', why: '写し取りが足りない（要る ' + (start + ref.frames) + '、ある ' + flat.L.length + '）' };
    }
    return { kind: 'ok', start, d0: cmpShift(flat, ref, start, 0), dPlus: cmpShift(flat, ref, start, 1), dMinus: cmpShift(flat, ref, start, -1) };
  }

  function judgeS22(m, o) {
    if (m.kind === 'unmeasured') return unmeasuredItem('S2-2', m.why);
    const notes = [];
    let ok = true;
    let value = 0;
    if (m.kind === 'fail') return s2Item('S2-2', VERDICT.FAIL, 0, o.tol, m.why);
    if (m.d0.bad) { ok = false; value = Number.MAX_VALUE; notes.push('NaN か無限大が ' + m.d0.bad + ' 個'); } else value = m.d0.max;
    if (!(value <= o.tol)) { ok = false; notes.push('最大の差 ' + fmtNum(value) + ' が許容 ' + fmtNum(o.tol) + ' を超えた'); }
    if (o.posAfterSeek !== o.expectedPos) { ok = false; notes.push('シーク直後の「今の位置」 ' + o.posAfterSeek + '（狙い ' + o.expectedPos + '）'); }
    if (!m.d0.n) { ok = false; notes.push('比べた点が 0'); }
    if (ok) return s2Item('S2-2', VERDICT.PASS, value, o.tol, '最大の差 ' + fmtNum(value) + '（許容 ' + fmtNum(o.tol) + '）。比べた ' + m.d0.n + ' 点×2 ch');
    return s2Item('S2-2', VERDICT.FAIL, value, o.tol, notes.join('、'));
  }

  function judgeS23(m, o) {
    if (m.kind === 'unmeasured') return unmeasuredItem('S2-3', m.why);
    if (m.kind === 'fail') return s2Item('S2-3', VERDICT.FAIL, 0, o.floor, m.why);
    const bad = m.dPlus.bad + m.dMinus.bad;
    const value = bad ? Number.MAX_VALUE : Math.min(m.dPlus.max, m.dMinus.max);
    const detail = '+1 ずらしの最大の差 ' + fmtNum(m.dPlus.max) + '・-1 ずらし ' + fmtNum(m.dMinus.max) + '（下限 ' + fmtNum(o.floor) + '）';
    if (bad) return s2Item('S2-3', VERDICT.FAIL, value, o.floor, 'NaN か無限大が ' + bad + ' 個。' + detail);
    if (!m.dPlus.n || !m.dMinus.n) return s2Item('S2-3', VERDICT.FAIL, value, o.floor, '比べた点が 0');
    if (value > o.floor) return s2Item('S2-3', VERDICT.PASS, value, o.floor, detail);
    return s2Item('S2-3', VERDICT.FAIL, value, o.floor, '1 サンプルのずれを見分けられない。' + detail);
  }

  // 4 本を読む（S2 の 3 項目で 1 回だけ）。読み込みにかかった時間を info へ。S1 の入れ物は捨てる（メモリ）
  function loadReal(t) {
    if (!t.cache.real) {
      t.cache.real = (async () => {
        try { t.mixer.stop(); t.mixer.clear(); } catch (e) { /* 空にできなくても読み込みは続ける */ }
        t.loaded = null;
        const t0 = t.env.now();
        let loaded;
        try {
          loaded = await t.env.Loader.loadStems({ base: t.env.base + t.info.bases.real, job: t.info.job, fetchFn: t.env.fetchFn, makeBuffer: t.env.makeBuffer });
        } catch (e) {
          t.outInfo.real_load_error = describeError(e);
          throw new UnmeasuredError('指定の曲の 4 本の読み込みに失敗: ' + describeError(e));
        }
        t.outInfo.real_load_ms = Math.round(t.env.now() - t0);
        t.alive();
        return loaded;
      })();
    }
    return t.cache.real;
  }

  // 3 秒を鳴らして写し取り、元の曲と比べた測定（S2-2・S2-3 で 1 回だけ）
  function measureS2Cut(t) {
    if (!t.cache.cut) {
      t.cache.cut = (async () => {
        const real = await loadReal(t);
        if (!t.info.mix_cut || !(t.info.cut_frames > 0) || !Number.isInteger(t.info.cut_start)) throw new UnmeasuredError('元の曲の場所か比べる区間が info に無い');
        const fetchFn = t.env.fetchFn || globalThis.fetch.bind(globalThis);
        let ref;
        try {
          const resp = await fetchFn(t.env.base + t.info.mix_cut);
          t.alive();
          if (!resp.ok) throw new Error('取り出しが ' + resp.status);
          ref = t.env.Loader.parseWav(await resp.arrayBuffer());
        } catch (e) {
          if (e instanceof HaltError) throw e;
          throw new UnmeasuredError('元の曲（mix_cut）が取れない: ' + describeError(e));
        }
        t.alive();
        if (ref.frames !== t.info.cut_frames) throw new UnmeasuredError('元の曲の長さ ' + ref.frames + ' が info の cut_frames ' + t.info.cut_frames + ' と違う');
        if (ref.sampleRate !== real.sampleRate) throw new UnmeasuredError('元の曲のサンプルレート ' + ref.sampleRate + ' が 4 本の ' + real.sampleRate + ' と違う');
        t.mixer.setSource(real);
        setGains(t, ALL);
        t.mixer.seek(t.info.cut_start);
        const posAfterSeek = t.mixer.positionFrames();
        const sec = t.info.cut_frames / real.sampleRate + t.cfg.s2MarginSec;
        const { flat } = await grab(t, async () => { t.mixer.play(); await t.sleep(sec); }, '指定の曲 3 秒');
        t.mixer.pause();
        return { m: measureCut(flat, ref), posAfterSeek };
      })();
    }
    return t.cache.cut;
  }

  // S2 の 1 項目の包み。「測れなかった」の理由を、その項目の結果にする
  const s2Run = (id, body) => async (t) => {
    try { return await body(t); } catch (e) {
      if (e instanceof UnmeasuredError) return unmeasuredItem(id, e.message);
      throw e;
    }
  };

  const runS21 = s2Run('S2-1', async (t) => {
    const real = await loadReal(t);
    const { res, checked } = judgeSamples(real, t.info.real, PARTS);
    const item = aggregate('S2-1', [{ label: '抜き取り ' + checked + ' 点', res }]);
    return item;
  });

  const runS22 = s2Run('S2-2', async (t) => {
    const { m, posAfterSeek } = await measureS2Cut(t);
    return judgeS22(m, { tol: t.cfg.s2Tolerance, posAfterSeek, expectedPos: t.info.cut_start });
  });

  const runS23 = s2Run('S2-3', async (t) => {
    const { m } = await measureS2Cut(t);
    return judgeS23(m, { floor: t.cfg.s2ShiftFloor });
  });

  // 項目を足す場所（1 か所）。[id, 関数(t) → 結果の 1 件] を、計画の番号の順に並べる。
  const ITEM_RUNNERS = [
    ['S1-1', runS11], ['S1-2', runS12], ['S1-3', runS13], ['S1-4', runS14], ['S1-5', runS15], ['S1-6', runS16], ['S1-7', runS17],
    ['S2-1', runS21], ['S2-2', runS22], ['S2-3', runS23],
  ];

  function describeError(e) { return (e && e.name ? e.name + ': ' : '') + String(e && e.message ? e.message : e); }

  // env: { Loader, Mixer, info, base, fetchFn?, makeBuffer?, createContext(rate), createCapture(ctx)→{node, arm(), disarm()→Promise<断片>},
  //        sleep(ms), now(), setTimer(fn, ms)→handle, clearTimer(handle), cfg? }
  // 返り: { items: [10 件], info: {…} }。例外は投げない（どこで失敗しても全項目に結果を付けて返す）
  async function runSelfTest(env) {
    const cfg = Object.assign({}, DEFAULTS, env.cfg || {});
    const info = env.info;
    const ids = info && Array.isArray(info.items) && info.items.length ? info.items : ITEM_IDS;
    const outInfo = { selftest_web: 'M4-B2b', capture_breaks: [], capture_stamp_repeats: [] };
    const ctl = { halted: false };
    const sleep = async (sec) => {
      if (ctl.halted) throw new HaltError();
      await env.sleep(sec * 1000);
      if (ctl.halted) throw new HaltError();
    };
    const allUnmeasured = (why) => ({ items: ids.map((id) => unmeasuredItem(id, why)), info: outInfo });

    const t0 = env.now();
    let loaded;
    try {
      loaded = await env.Loader.loadStems({ base: env.base + info.bases.syn, job: info.job, fetchFn: env.fetchFn, makeBuffer: env.makeBuffer });
    } catch (e) {
      outInfo.load_error = describeError(e);
      return allUnmeasured('人工の音の読み込みに失敗: ' + describeError(e));
    }
    outInfo.syn_load_ms = Math.round(env.now() - t0);
    if (info.syn_frames && loaded.frames !== info.syn_frames) {
      return allUnmeasured('人工の音の長さ ' + loaded.frames + ' が info の ' + info.syn_frames + ' と違う');
    }

    let ctx;
    let capture;
    let mixer;
    const flags = { ended: false };
    try {
      ctx = env.createContext(loaded.sampleRate);
      capture = await env.createCapture(ctx);
      if (ctx.state !== 'running') {
        await Promise.race([Promise.resolve(ctx.resume && ctx.resume()), env.sleep(cfg.ctxResumeWaitSec * 1000)]);
      }
      outInfo.ctx = { sampleRate: ctx.sampleRate, state: ctx.state, baseLatency: ctx.baseLatency, outputLatency: ctx.outputLatency };
      if (ctx.state !== 'running') return allUnmeasured('音の文脈が動き出さなかった（state=' + ctx.state + '）');
      mixer = new env.Mixer(ctx, { destination: capture.node, onStateChange: (s, r) => { if (r === 'ended') flags.ended = true; } });
      mixer.setSource(loaded);
    } catch (e) {
      outInfo.setup_error = describeError(e);
      return allUnmeasured('準備に失敗（写し取りの部品・文脈・ミキサー）: ' + describeError(e));
    }

    const t = { cfg, info, env, mixer, ctx, capture, loaded, frames: loaded.frames, rate: loaded.sampleRate, sleep, flags,
                ramp: info.ramp_scale || cfg.rampScale, div: info.right_div || cfg.rightDiv,
                outInfo, cache: {}, alive: () => { if (ctl.halted) throw new HaltError(); } };
    const results = new Map();
    let stopReason = null;
    for (const [id, fn] of ITEM_RUNNERS) {
      if (!ids.includes(id)) continue;
      if (stopReason) { results.set(id, unmeasuredItem(id, stopReason)); continue; }
      let timer = null;
      t.itemId = id;
      try {
        const guard = new Promise((_, reject) => { timer = env.setTimer(() => reject(new TimeoutError(id + ' が ' + cfg.itemTimeoutSec + ' 秒で終わらなかった')), cfg.itemTimeoutSec * 1000); });
        results.set(id, await Promise.race([fn(t), guard]));
      } catch (e) {
        if (e instanceof TimeoutError) { ctl.halted = true; stopReason = '前の項目（' + id + '）が時間切れで、状態が分からなくなった'; }
        results.set(id, unmeasuredItem(id, (e instanceof TimeoutError ? '時間切れ: ' : '例外: ') + describeError(e)));
      } finally {
        if (timer !== null) env.clearTimer(timer);
      }
    }
    try { ctl.halted = true; mixer.stop(); } catch (e) { /* 止められなくても結果は返す */ }
    return {
      items: ids.map((id) => results.get(id) || unmeasuredItem(id, '項目 ' + id + ' の流れが無い（info.items に知らない番号）')),
      info: outInfo,
    };
  }

  // ---------------------------------------------------------------- 3. 窓の入口

  function pageBase(pathname) {
    const m = /^\/[^/]+\//.exec(pathname);
    return m ? m[0] : '/';
  }

  async function bootstrap() {
    const log = (m) => { const el = document.getElementById('log'); if (el) el.textContent += m + '\n'; };
    const base = pageBase(location.pathname);
    let result;
    let reportUrl = 'api/selftest_report';
    try {
      const info = await (await fetch(base + 'selftest/info.json')).json();
      if (info && info.report) reportUrl = info.report;
      const env = {
        Loader: root.StemLoader, Mixer: root.StemMixer, info, base,
        createContext: (rate) => root.StemMixer.createContext(rate),
        createCapture: async (ctx) => {
          const url = URL.createObjectURL(new Blob([CAPTURE_SOURCE], { type: 'text/javascript' }));
          try { await ctx.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); }
          const node = new AudioWorkletNode(ctx, CAPTURE_PROCESSOR_NAME, { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [2],
            channelCount: 2, channelCountMode: 'explicit', channelInterpretation: 'discrete' });
          node.connect(ctx.destination); // 出力は無音のまま。処理を回すためだけにつなぐ
          return {
            node,
            arm: () => node.port.postMessage('arm'),
            disarm: () => new Promise((resolve) => { node.port.onmessage = (e) => resolve(e.data.chunks); node.port.postMessage('disarm'); }),
          };
        },
        sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
        now: () => performance.now(),
        setTimer: (fn, ms) => setTimeout(fn, ms),
        clearTimer: (h) => clearTimeout(h),
      };
      result = await runSelfTest(env);
    } catch (e) {
      result = { items: ITEM_IDS.map((id) => unmeasuredItem(id, '自己試験の入口で失敗: ' + describeError(e))), info: {} };
    }
    result.info.userAgent = navigator.userAgent;
    log(result.items.map((i) => i.id + ' ' + i.verdict).join('\n'));
    // 送ったあとは何も鳴らさない（runSelfTest がミキサーを止めてある）。送るのは 1 回だけ
    try {
      await fetch(base + reportUrl, { method: 'POST', body: JSON.stringify(result) });
    } catch (e) { log('結果を送れなかった: ' + describeError(e)); }
  }

  if (typeof window !== 'undefined' && typeof document !== 'undefined' && !(typeof module === 'object' && module && module.exports)) {
    window.addEventListener('load', () => { bootstrap(); });
  }

  return { PARTS, VERDICT, ITEM_IDS, DEFAULTS, STAGES, CANDS, ITEM_RUNNERS, CAPTURE_SOURCE, CAPTURE_PROCESSOR_NAME, TimeoutError,
           kOf, flatten, STAMP_REPEAT_RUN_MAX, captureProblem, readSegments, judgeStart, judgeSeekPlaying, judgeGains, judgePause, judgeEnd, aggregate,
           unmeasuredItem, runSelfTest, pageBase, judgeSamples, measureCut, judgeS22, judgeS23 };
});
