// Campaign page: wheel, scratch card, stamp card, check-in, serial redemption, referral and invite landing.
// The contact is identified by the signed ?t= token in the link the bot sent; /join?ref= is the invitee landing.
(function () {
  "use strict";

  var app = document.getElementById("app");
  var params = new URLSearchParams(location.search);
  var token = params.get("t") || "";
  var match = location.pathname.match(/^\/c\/(\d+)(\/join)?/);
  var campaignId = match && match[1];
  var isJoin = !!(match && match[2]);
  var state = null;
  var wheelTurn = 0;

  // ---- tiny DOM helper (text is always set via textContent) ------------------

  function h(tag, attrs) {
    var el = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (v === null || v === undefined || v === false) return;
      if (k === "text") el.textContent = v;
      else if (k === "class") el.className = v;
      else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    });
    for (var i = 2; i < arguments.length; i++) {
      var c = arguments[i];
      if (c === null || c === undefined || c === false) continue;
      (Array.isArray(c) ? c : [c]).forEach(function (n) {
        if (n) el.appendChild(typeof n === "string" ? document.createTextNode(n) : n);
      });
    }
    return el;
  }

  function api(path, body) {
    var opts = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {};
    return fetch("/api/c/" + campaignId + path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "發生錯誤，請稍後再試");
        return data;
      });
    });
  }

  function render(nodes) {
    app.replaceChildren.apply(app, nodes.filter(Boolean));
  }

  function fail(message) {
    render([h("div", { class: "card center" }, h("p", { class: "error", text: message }))]);
  }

  function applyColor(color) {
    if (color && /^#[0-9a-fA-F]{6}$/.test(color)) document.documentElement.style.setProperty("--brand", color);
  }

  function hero(c) {
    document.title = c.name;
    applyColor(c.color);
    return h("header", { class: "hero" },
      h("div", { class: "kind", text: c.kind_label || "" }),
      h("h1", { text: c.name }),
      c.intro ? h("p", { text: c.intro }) : null,
      c.ends_at ? h("p", { class: "small", text: "活動至 " + new Date(c.ends_at).toLocaleDateString() }) : null);
  }

  function dialog(icon, title, body) {
    var overlay = h("div", { class: "overlay", role: "dialog", "aria-modal": "true" },
      h("div", { class: "dialog" },
        h("div", { class: "big", text: icon, "aria-hidden": "true" }),
        h("h3", { text: title }),
        body ? h("p", { text: body }) : null,
        h("button", { class: "btn", text: "好", onclick: function () { overlay.remove(); } })));
    document.body.appendChild(overlay);
    overlay.querySelector("button").focus();
  }

  function rewardBody(r) {
    return [r.code ? "序號：" + r.code : "", r.message || "", "獎品也已傳到聊天室。"].filter(Boolean).join("\n");
  }

  function showError(el, err) {
    el.textContent = err.message;
  }

  function rewardsCard(rewards) {
    if (!rewards || !rewards.length) return null;
    return h("section", { class: "card" },
      h("h2", { text: "我的獎品" }),
      rewards.map(function (r) {
        return h("div", { class: "reward" + (r.redeemed ? " used" : "") },
          h("div", { class: "row" },
            h("b", { class: "grow", text: r.name }),
            h("span", { class: "pill", text: r.redeemed ? "已使用" : new Date(r.created_at).toLocaleDateString() })),
          r.code ? h("div", { class: "code-line", text: r.code }) : null,
          r.message ? h("div", { class: "small muted", text: r.message }) : null);
      }));
  }

  function closedCard(reason) {
    return h("section", { class: "card center" }, h("p", { class: "muted", text: reason }));
  }

  // ---- kinds ---------------------------------------------------------------------

  function playsText(left) {
    var parts = [];
    if (left.today !== null) parts.push("今天還有 " + left.today + " 次");
    if (left.total !== null) parts.push("總共還有 " + left.total + " 次");
    return parts.join("・") || "不限次數";
  }

  function noPlays(left) {
    return left.today === 0 || left.total === 0;
  }

  var SEGMENT_COLORS = ["var(--brand)", "#f2c46d", "#ffffff", "#7cc6b0", "#f19c79", "#efeee9"];

  function wheelCard() {
    var prizes = state.prizes;
    var size = 680;
    var canvas = h("canvas", { width: size, height: size, role: "img", "aria-label": "輪盤：" + prizes.map(function (p) { return p.name; }).join("、") });
    var ctx = canvas.getContext("2d");
    var seg = (Math.PI * 2) / Math.max(prizes.length, 1);
    var brand = getComputedStyle(document.documentElement).getPropertyValue("--brand").trim() || "#1f6f5c";
    prizes.forEach(function (p, i) {
      var start = -Math.PI / 2 + i * seg;
      var color = SEGMENT_COLORS[i % SEGMENT_COLORS.length].replace("var(--brand)", brand);
      if (i === prizes.length - 1 && i % SEGMENT_COLORS.length === 0 && i > 0) color = SEGMENT_COLORS[1];
      ctx.beginPath();
      ctx.moveTo(size / 2, size / 2);
      ctx.arc(size / 2, size / 2, size / 2 - 6, start, start + seg);
      ctx.closePath();
      ctx.fillStyle = color;
      ctx.fill();
      ctx.strokeStyle = "rgba(0,0,0,.12)";
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.save();
      ctx.translate(size / 2, size / 2);
      ctx.rotate(start + seg / 2);
      ctx.fillStyle = color === brand ? "#ffffff" : "#1e1f1c";
      ctx.font = "bold 30px system-ui, sans-serif";
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      var label = p.name.length > 7 ? p.name.slice(0, 6) + "…" : p.name;
      ctx.fillText(label, size / 2 - 36, 0);
      ctx.restore();
    });
    ctx.beginPath();
    ctx.arc(size / 2, size / 2, 46, 0, Math.PI * 2);
    ctx.fillStyle = brand;
    ctx.fill();
    canvas.style.transform = "rotate(" + wheelTurn + "deg)";

    var err = h("p", { class: "error center small", "aria-live": "polite" });
    var button = h("button", { class: "btn", text: "開始抽獎", disabled: noPlays(state.plays_left) || !!state.campaign.closed_reason });
    button.addEventListener("click", function () {
      button.disabled = true;
      err.textContent = "";
      api("/play", { t: token }).then(function (res) {
        var index = prizes.findIndex(function (p) { return p.id === res.prize_id; });
        if (index < 0) index = prizes.findIndex(function (p) { return p.kind === "none"; });
        if (index < 0) index = 0;
        var segDeg = 360 / prizes.length;
        var target = (360 - (index + 0.5) * segDeg + (Math.random() - 0.5) * segDeg * 0.6 + 360) % 360;
        wheelTurn += 360 * 5 + ((target - (wheelTurn % 360)) + 360) % 360;
        canvas.style.transform = "rotate(" + wheelTurn + "deg)";
        var done = function () {
          if (res.won) dialog("🎉", "恭喜抽中「" + res.name + "」", rewardBody(res.reward));
          else dialog("🍀", res.name, "下次一定會更好運！");
          state = res.state;
          draw();
        };
        var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        setTimeout(done, reduced ? 50 : 4300);
      }).catch(function (e) {
        showError(err, e);
        button.disabled = false;
      });
    });

    return h("section", { class: "card" },
      h("div", { class: "wheel-wrap" }, h("div", { class: "pointer", "aria-hidden": "true" }), canvas),
      button,
      h("p", { class: "muted small center", text: playsText(state.plays_left) }),
      err);
  }

  function scratchCard() {
    var prizeBox = h("div", { class: "prize" }, h("span", { class: "muted", text: "按下方按鈕領一張刮刮卡" }));
    var canvas = h("canvas", { "aria-label": "刮刮卡塗層，用手指刮開" });
    var box = h("div", { class: "scratch" }, prizeBox, canvas);
    var err = h("p", { class: "error center small", "aria-live": "polite" });
    var button = h("button", { class: "btn", text: "領一張刮刮卡", disabled: noPlays(state.plays_left) || !!state.campaign.closed_reason });
    var result = null;
    var revealed = false;
    var ctx;

    function cover(label) {
      var rect = box.getBoundingClientRect();
      canvas.width = Math.max(rect.width, 1) * 2;
      canvas.height = Math.max(rect.height, 1) * 2;
      ctx = canvas.getContext("2d");
      ctx.globalCompositeOperation = "source-over";
      var grad = ctx.createLinearGradient(0, 0, canvas.width, canvas.height);
      grad.addColorStop(0, "#b9b8b1");
      grad.addColorStop(0.5, "#d9d8d2");
      grad.addColorStop(1, "#a9a8a1");
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.fillStyle = "#55564f";
      ctx.font = "bold " + Math.round(canvas.height / 9) + "px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(label, canvas.width / 2, canvas.height / 2);
      canvas.style.opacity = "1";
    }

    function scratchedRatio() {
      var data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
      var clear = 0;
      for (var i = 3; i < data.length; i += 64) if (data[i] === 0) clear++;
      return clear / (data.length / 64);
    }

    function reveal() {
      if (revealed || !result) return;
      revealed = true;
      canvas.style.opacity = "0";
      if (result.won) dialog("🎉", "刮中「" + result.name + "」", rewardBody(result.reward));
      else dialog("🍀", result.name, "下次一定會更好運！");
      state = result.state;
      button.disabled = noPlays(state.plays_left) || !!state.campaign.closed_reason;
      button.textContent = "再領一張";
      playsLine.textContent = playsText(state.plays_left);
      var rewards = rewardsCard(state.rewards);
      var old = document.getElementById("rewards");
      if (rewards) { rewards.id = "rewards"; old ? old.replaceWith(rewards) : app.appendChild(rewards); }
    }

    function scratchAt(e) {
      if (!result || revealed || !ctx) return;
      var rect = canvas.getBoundingClientRect();
      var x = (e.clientX - rect.left) * (canvas.width / rect.width);
      var y = (e.clientY - rect.top) * (canvas.height / rect.height);
      ctx.globalCompositeOperation = "destination-out";
      ctx.beginPath();
      ctx.arc(x, y, canvas.width / 14, 0, Math.PI * 2);
      ctx.fill();
    }

    var drawing = false;
    canvas.addEventListener("pointerdown", function (e) { drawing = true; canvas.setPointerCapture(e.pointerId); scratchAt(e); });
    canvas.addEventListener("pointermove", function (e) { if (drawing) scratchAt(e); });
    canvas.addEventListener("pointerup", function () {
      drawing = false;
      if (result && !revealed && scratchedRatio() > 0.45) reveal();
    });

    button.addEventListener("click", function () {
      button.disabled = true;
      err.textContent = "";
      api("/play", { t: token }).then(function (res) {
        result = res;
        revealed = false;
        prizeBox.replaceChildren(
          h("span", { text: res.won ? "🎉" : "🍀", "aria-hidden": "true", style: "font-size:34px" }),
          h("b", { text: res.name }),
          h("span", { class: "muted small", text: res.won ? "恭喜中獎！" : "謝謝參加" }));
        cover("刮開這裡 ✦");
        button.textContent = "刮開上方塗層";
      }).catch(function (e) {
        showError(err, e);
        button.disabled = false;
      });
    });

    var playsLine = h("p", { class: "muted small center", text: playsText(state.plays_left) });
    requestAnimationFrame(function () { cover("刮刮樂"); });
    // Keyboard and switch users can reveal without scratching.
    var revealBtn = h("button", { class: "btn ghost", text: "直接揭曉", onclick: function () { if (result && !revealed) reveal(); } });
    return h("section", { class: "card" }, box, button, revealBtn, playsLine, err);
  }

  function stampCard() {
    var balance = state.balance;
    var next = state.prizes.find(function (p) { return p.cost > balance; });
    var goal = next ? next.cost : (state.prizes.length ? state.prizes[state.prizes.length - 1].cost : 10);
    var cells = Math.min(Math.max(goal, 5), 20);
    var stamps = [];
    for (var i = 0; i < cells; i++) {
      var on = i < balance;
      stamps.push(h("div", { class: "stamp" + (on ? " on" : ""), text: on ? "★" : String(i + 1), "aria-hidden": "true" }));
    }
    var err = h("p", { class: "error small", "aria-live": "polite" });
    var closed = !!state.campaign.closed_reason;

    return [
      h("section", { class: "card center" },
        h("div", { class: "muted small", text: "目前點數" }),
        h("div", { class: "stat", text: String(balance) }),
        h("div", { class: "stamps", role: "img", "aria-label": "已集 " + balance + " 點" }, stamps),
        next ? h("p", { class: "muted small", text: "再 " + (next.cost - balance) + " 點可兌換「" + next.name + "」" }) : null),
      state.prizes.length ? h("section", { class: "card" },
        h("h2", { text: "兌換獎項" }),
        state.prizes.map(function (p) {
          var btn = h("button", { class: "btn", text: p.in_stock ? "兌換" : "已換完", disabled: closed || !p.affordable || !p.in_stock });
          btn.addEventListener("click", function () {
            if (!confirm("用 " + p.cost + " 點兌換「" + p.name + "」？")) return;
            btn.disabled = true;
            api("/exchange", { t: token, prize_id: p.id }).then(function (res) {
              state = res.state;
              draw();
              dialog("🎁", "已兌換「" + res.reward.name + "」", rewardBody(res.reward));
            }).catch(function (e) { showError(err, e); btn.disabled = false; });
          });
          return h("div", { class: "tier" },
            h("div", { class: "grow" }, h("b", { text: p.name }), h("div", { class: "muted small", text: p.cost + " 點" + (p.message ? "・" + p.message : "") })),
            btn);
        }), err) : null,
      state.history.length ? h("section", { class: "card" },
        h("h2", { text: "點數紀錄" }),
        state.history.map(function (t) {
          return h("div", { class: "row small", style: "padding:6px 0" },
            h("span", { class: "grow", text: t.reason || "點數" }),
            h("span", { class: "muted", text: new Date(t.created_at).toLocaleDateString() }),
            h("b", { text: (t.delta > 0 ? "+" : "") + t.delta }));
        })) : null,
    ];
  }

  var WEEKDAYS = "日一二三四五六";

  function checkinCard() {
    var todayIso = state.week[state.week.length - 1].date;
    var err = h("p", { class: "error small center", "aria-live": "polite" });
    var btn = h("button", { class: "btn", text: state.checked_today ? "今天已簽到 ✓" : "立即簽到", disabled: state.checked_today || !!state.campaign.closed_reason });
    btn.addEventListener("click", function () {
      btn.disabled = true;
      api("/checkin", { t: token }).then(function (res) {
        state = res.state;
        draw();
        var lines = ["已連續簽到 " + res.streak + " 天"];
        if (res.points) lines.push("「" + res.card + "」+" + res.points + " 點");
        if (res.reward) lines.push("獲得「" + res.reward.name + "」\n" + rewardBody(res.reward));
        dialog("✅", "簽到成功", lines.join("\n"));
      }).catch(function (e) { showError(err, e); btn.disabled = false; });
    });
    var perks = [];
    if (state.points_per_day) perks.push("每天簽到「" + state.card_name + "」+" + state.points_per_day + " 點");
    if (state.streak_days && state.streak_prize) perks.push("每連續 " + state.streak_days + " 天送「" + state.streak_prize + "」");

    return h("section", { class: "card" },
      h("div", { class: "center" },
        h("div", { class: "muted small", text: "連續簽到" }),
        h("div", { class: "stat", text: state.streak + " 天" })),
      h("div", { class: "week" }, state.week.map(function (d) {
        var date = new Date(d.date + "T00:00:00");
        return h("div", { class: "day" + (d.done ? " on" : "") + (d.date === todayIso ? " today" : "") },
          d.date === todayIso ? "今天" : "週" + WEEKDAYS[date.getDay()],
          h("span", { text: d.done ? "✓" : String(date.getDate()) }));
      })),
      btn,
      perks.length ? h("p", { class: "muted small center", text: perks.join("・") }) : null,
      state.card_url ? h("a", { class: "btn ghost", href: state.card_url, text: "查看集點卡" }) : null,
      err);
  }

  function redeemCard() {
    var input = h("input", { placeholder: "輸入序號", autocomplete: "off", autocapitalize: "characters", "aria-label": "序號" });
    var err = h("p", { class: "error small", "aria-live": "polite" });
    var btn = h("button", { class: "btn", text: "兌換", disabled: !!state.campaign.closed_reason });
    var form = h("form", { class: "card" }, h("h2", { text: "輸入序號兌換好禮" }), input, h("div", { style: "height:12px" }), btn, err);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      if (!input.value.trim()) return;
      btn.disabled = true;
      err.textContent = "";
      api("/redeem", { t: token, code: input.value.trim() }).then(function (res) {
        state = res.state;
        draw();
        if (res.reward) dialog("🎉", "兌換成功：「" + res.reward.name + "」", rewardBody(res.reward));
        else dialog("✅", "兌換成功", "");
      }).catch(function (e2) { showError(err, e2); btn.disabled = false; });
    });
    return form;
  }

  function referralCard() {
    var copied = h("p", { class: "muted small center", "aria-live": "polite" });
    function share() {
      var text = "加入「" + state.campaign.name + "」，使用我的邀請碼 " + state.invite_code + " 領好禮！";
      if (navigator.share) {
        navigator.share({ title: state.campaign.name, text: text, url: state.share_url }).catch(function () {});
      } else if (navigator.clipboard) {
        navigator.clipboard.writeText(text + "\n" + state.share_url).then(function () { copied.textContent = "已複製邀請訊息，貼給朋友吧！"; });
      } else {
        copied.textContent = state.share_url;
      }
    }
    var perks = [];
    if (state.invitee_prize) perks.push("朋友加入得「" + state.invitee_prize + "」");
    if (state.inviter_prize) perks.push("你也得「" + state.inviter_prize + "」");
    return h("section", { class: "card" },
      h("h2", { class: "center", text: "我的邀請碼" }),
      h("div", { class: "code", text: state.invite_code }),
      h("button", { class: "btn", text: "分享給朋友", onclick: share, disabled: !!state.campaign.closed_reason }),
      copied,
      perks.length ? h("p", { class: "center small", text: perks.join("，") }) : null,
      h("p", { class: "muted small center", text: "已邀請 " + state.invited + " 位" + (state.max_invites ? "（上限 " + state.max_invites + " 位）" : "") }),
      h("p", { class: "muted small", text: "朋友加入官方帳號後，在聊天室輸入「邀請碼 " + state.invite_code + "」即可。" }));
  }

  var KINDS = { wheel: wheelCard, scratch: scratchCard, stamp: stampCard, checkin: checkinCard, redeem: redeemCard, referral: referralCard };

  function draw() {
    var c = state.campaign;
    var body = KINDS[c.kind] ? KINDS[c.kind]() : null;
    var rewards = rewardsCard(state.rewards);
    if (rewards) rewards.id = "rewards";
    render([hero(c)].concat(c.closed_reason ? [closedCard(c.closed_reason)] : []).concat(body ? (Array.isArray(body) ? body : [body]) : []).concat([rewards]));
  }

  // ---- invite landing ------------------------------------------------------------------

  function drawJoin(info) {
    var c = info.campaign;
    var copied = h("p", { class: "muted small center", "aria-live": "polite" });
    var copy = h("button", { class: "btn ghost", text: "複製邀請碼", onclick: function () {
      if (navigator.clipboard) navigator.clipboard.writeText(info.message).then(function () { copied.textContent = "已複製「" + info.message + "」"; });
    } });
    render([
      hero({ name: c.name, intro: c.intro, color: c.color, kind_label: "好友邀請" }),
      c.closed_reason ? closedCard(c.closed_reason) : h("section", { class: "card" },
        h("p", { class: "center", text: "你的朋友邀請你加入「" + info.bot_name + "」" + (info.invitee_prize ? "，加入即可獲得「" + info.invitee_prize + "」！" : "！") }),
        h("div", { class: "code", text: info.message.replace(/^邀請碼\s*/, "") }),
        info.line_link ? h("a", { class: "btn", href: info.line_link, text: "用 LINE 加入並送出邀請碼" }) : null,
        info.webchat_url ? h("a", { class: "btn" + (info.line_link ? " ghost" : ""), href: info.webchat_url, text: "在網站聊天室加入" }) : null,
        copy,
        copied,
        h("p", { class: "muted small", text: "加入後在聊天室傳送「" + info.message + "」即可領取。" })),
    ]);
  }

  // ---- boot ----------------------------------------------------------------------------

  if (!campaignId) return fail("找不到活動");
  if (isJoin) {
    api("/join?ref=" + encodeURIComponent(params.get("ref") || "")).then(drawJoin).catch(function (e) { fail(e.message); });
  } else if (!token) {
    fail("請從聊天室裡的活動按鈕開啟這個頁面。");
  } else {
    api("?t=" + encodeURIComponent(token)).then(function (data) { state = data; draw(); }).catch(function (e) { fail(e.message); });
  }
})();
