/**
/** @OnlyCurrentDoc */
 * 매매기록 페이지 닉네임·접속 기록 (운영자 전용 구글 시트)
 *
 * 설치: 구글 시트 → 확장 프로그램 → Apps Script → 이 코드 전체 붙여넣기 → 저장
 *       → 배포 → 새 배포 → 유형 '웹 앱' → 실행: 나, 액세스 권한: 모든 사용자 → 배포
 *       → 나온 웹 앱 주소(https://script.google.com/macros/s/…/exec)를 page.html 의 NICK_API 에 넣는다.
 *
 * 시트 두 개를 자동으로 만든다.
 *  - users : 기기 ID, 닉네임, 처음 접속, 마지막 접속, 접속 횟수, 앱 설치 여부, 기기
 *  - visits: 접속 시각, 닉네임, 기기 ID, 앱 설치 여부, 기기
 * 닉네임은 기기마다 한 번만 정할 수 있고(고정), 다른 기기가 이미 쓰는 닉네임은 쓸 수 없다.
 * 운영자가 바꾸거나 지우려면 users 시트에서 직접 고친다.
 */
const NICK_RE = /^[가-힣a-zA-Z0-9_]{2,12}$/;

function sheet_(name, header) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sh = ss.getSheetByName(name);
  if (!sh) { sh = ss.insertSheet(name); sh.appendRow(header); sh.setFrozenRows(1); }
  return sh;
}

function out_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function doPost(e) {
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const req = JSON.parse(e.postData.contents || "{}");
    const id = String(req.id || "").slice(0, 40);
    if (!/^[a-z0-9-]{8,40}$/.test(id)) return out_({ ok: false, reason: "bad_id" });
    const app = req.app ? "앱" : "브라우저";
    const dev = String(req.dev || "").slice(0, 10);
    const now = new Date();
    const users = sheet_("users", ["기기 ID", "닉네임", "처음 접속", "마지막 접속", "접속 횟수", "앱 설치", "기기"]);
    const rows = users.getDataRange().getValues();
    let row = -1;
    for (let i = 1; i < rows.length; i++) if (rows[i][0] === id) { row = i; break; }
    let nick = row > 0 ? String(rows[row][1] || "") : "";

    if (req.action === "register" && !nick) {
      const want = String(req.nick || "").trim();
      if (!NICK_RE.test(want)) return out_({ ok: false, reason: "invalid" });
      const taken = rows.some((r, i) => i > 0 && String(r[1]).toLowerCase() === want.toLowerCase());
      if (taken) return out_({ ok: false, reason: "taken" });
      nick = want;
      if (row > 0) users.getRange(row + 1, 2).setValue(nick);
    }

    if (row > 0) {
      users.getRange(row + 1, 4, 1, 4).setValues([[now, Number(rows[row][4] || 0) + 1, app, dev]]);
    } else {
      users.appendRow([id, nick, now, now, 1, app, dev]);
    }
    sheet_("visits", ["접속 시각", "닉네임", "기기 ID", "앱 설치", "기기"]).appendRow([now, nick || "익명", id, app, dev]);
    return out_({ ok: true, nick: nick });
  } catch (err) {
    return out_({ ok: false, reason: "error" });
  } finally {
    lock.releaseLock();
  }
}
