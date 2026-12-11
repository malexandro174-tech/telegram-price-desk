"use strict";
const $ = (s) => document.querySelector(s),
  esc = (x) =>
    String(x ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
const icon = (x) => `<svg aria-hidden="true"><use href="#${x}"/></svg>`,
  rub = (x) =>
    new Intl.NumberFormat("ru-RU", {
      style: "currency",
      currency: "RUB",
      minimumFractionDigits: x % 100 ? 2 : 0,
      maximumFractionDigits: 2,
    }).format(x / 100);
const modes = {
  wholesale: [
    "Оптовый заказ",
    "Материалы, согласование замены и расчёт доставки.",
  ],
  clinic: [
    "Стоматология",
    "Стоимость услуг по прайсу и демонстрационная запись на приём.",
  ],
  catalog: ["Прайс-лист", "Один источник цен для диалогов, расчётов и записи."],
  tickets: [
    "Журнал заявок",
    "Подтверждённые обращения и выгрузка для менеджера.",
  ],
};
let tab = "",
  state = null,
  cat = null,
  tickets = [],
  voiceOn = false,
  voiceExample = false,
  locked = false,
  noticeTimer = null,
  recorder = null;
const idName = "pricebot.session.v1";
let session = sessionStorage.getItem(idName);
if (!session) {
  session = crypto.randomUUID();
  sessionStorage.setItem(idName, session);
}
function toast(msg) {
  const t = $("#toast");
  t.hidden = false;
  t.textContent = msg;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => (t.hidden = true), 4200);
}
async function api(url, options = {}) {
  const r = await fetch(url, options);
  if (!r.ok) {
    let msg = "Ошибка запроса. Повторите ещё раз.";
    try {
      const j = await r.json();
      if (typeof j.detail === "string") msg = j.detail;
    } catch {}
    throw Error(msg);
  }
  return r.json();
}
async function chat(payload = {}) {
  const data = { session, scope: tab, ...payload };
  if (payload.text || payload.action || payload.reset)
    data.event = crypto.randomUUID();
  return api("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}
async function busy(task) {
  if (locked) return;
  locked = true;
  try {
    await task();
  } catch (e) {
    toast(e.message);
  } finally {
    locked = false;
  }
}
function badge(t, style = "neutral") {
  return `<span class="badge ${style}">${esc(t)}</span>`;
}
function showModal(html) {
  $("#modalbody").innerHTML = html;
  if (!$("#modal").open) $("#modal").showModal();
}
function setTop(label, ic, click) {
  const b = $("#topact");
  b.innerHTML = icon(ic) + esc(label);
  b.onclick = click;
}
async function selectTab(next, seed = true) {
  if (!modes[next]) next = "wholesale";
  tab = next;
  history.replaceState(null, "", "#" + next);
  document.querySelectorAll(".nav").forEach((x) => {
    x.classList.toggle("on", x.dataset.tab === tab);
    if (x.dataset.tab === tab) x.setAttribute("aria-current", "page");
    else x.removeAttribute("aria-current");
  });
  $("#title").textContent = modes[tab][0];
  $("#sub").textContent = modes[tab][1];
  $("#crumb").textContent =
    tab === "wholesale" || tab === "clinic" ? "Диалоги" : modes[tab][0];
  $("#kicker").textContent =
    tab === "wholesale" || tab === "clinic"
      ? "Чат-бот по прайсу"
      : "Рабочее место менеджера";
  document.title = "Прайсбюро · " + modes[tab][0];
  if (tab === "wholesale" || tab === "clinic") {
    setTop("Новый диалог", "refresh", () =>
      busy(async () => {
        state = await chat({ reset: true });
        renderDialog();
      }),
    );
    state = await chat();
    if (
      seed &&
      state.messages.length === 1 &&
      !sessionStorage.getItem("seed." + tab)
    ) {
      state = await chat({ action: "sample" });
      sessionStorage.setItem("seed." + tab, "1");
    }
    renderDialog();
  } else if (tab === "catalog") {
    setTop("Загрузить прайс", "upload", openImport);
    cat = await api("/api/catalog");
    renderCatalog("all");
  } else {
    setTop("Скачать CSV", "download", () => {
      window.location.assign("/api/tickets.csv");
    });
    tickets = await api("/api/tickets");
    renderTickets();
  }
}
function renderDialog() {
  const q = state.quote,
    isW = tab === "wholesale",
    stage = state.stage;
  const status =
    stage === "done"
      ? ["Подтверждено", "ok"]
      : stage === "review"
        ? ["На подтверждении", ""]
        : q.items.some((x) => x.status === "proposal")
          ? ["Нужно согласование", ""]
          : q.complete
            ? ["По прайсу", "ok"]
            : ["Черновик", "neutral"];
  const messages = state.messages
    .map(
      (m) =>
        `<div class="bubble ${m.role === "user" ? "user" : ""}"><span class="who">${m.role === "bot" ? "Прайс-бот" : m.via === "voice" ? "Клиент · голос" : m.via === "transcript" ? "Клиент · расшифровка" : "Клиент"}</span>${esc(m.text)}</div>`,
    )
    .join("");
  const items = q.items
    .map(
      (i) =>
        `<div class="summaryitem"><div class="itemtitle"><b>${esc(i.name)}</b><b>${["ready", "substituted"].includes(i.status) ? rub(i.total) : "—"}</b></div><div class="details">${esc(i.qty.replace(".", ","))} ${esc(i.unit)} × ${rub(i.price)}</div>${i.status === "proposal" ? `<div class="suggest">В прайсе ${esc(i.stock)} ${esc(i.unit)} · предложен аналог<br>${esc(i.alt.name)} по ${rub(i.alt.price)}/${esc(i.unit)}</div>` : i.status === "substituted" ? '<div class="suggest ok">Клиент согласовал замену</div>' : i.status === "missing" ? '<div class="suggest">Требуется уточнение у клиента</div>' : ""}</div>`,
    )
    .join("");
  const subtotalLabel =
    !q.complete && q.items.length
      ? "Позиции в наличии"
      : isW
        ? "Материалы"
        : "Стоимость услуги";
  const totalLabel =
    stage === "done" || stage === "review"
      ? "Итого"
      : q.complete
        ? "Итого по прайсу"
        : "Промежуточный итог";
  $("#content").innerHTML =
    `<div class="grid"><div class="panel"><div class="panelhead"><span class="avatar">${icon("bot")}</span><div><h2>Диалог с клиентом</h2><p>${isW ? "Отдел снабжения" : "Регистратура"} · тестовый чат</p></div><span class="mode">Песочница</span></div><div class="chatbody" id="messages" aria-label="Сообщения">${messages}</div><div class="actions">${state.order ? '<button class="chip" id="openJournal">Открыть в журнале</button>' : state.actions.map((a) => `<button class="chip" data-action="${esc(a.id)}">${esc(a.label)}</button>`).join("")}</div><form class="composer" id="composer"><button type="button" class="iconbtn" id="voice" title="Голосовой ввод" aria-label="Голосовой ввод">${icon("mic")}</button><label class="sr" for="entry">Сообщение клиента</label><input id="entry" autocomplete="off" maxlength="2000" placeholder="Сообщение клиента…"><button class="iconbtn send" aria-label="Отправить сообщение">${icon("arrow")}</button></form></div><div><div class="panel"><div class="boxhead">${icon(isW ? "boxes" : "clinic")}<h2>${isW ? "Расчёт заказа" : "Карточка записи"}</h2></div><div class="quotestate">${badge(...status)}</div>${items || `<div class="empty">${isW ? "Здесь появятся позиции из запроса." : "Выберите услугу, чтобы увидеть стоимость."}</div>`}${state.slot ? `<div class="helper">${icon("check")}${esc(state.slot)} · МСК</div>` : ""}${state.address ? `<div class="helper">${icon("pin")}${esc(state.address)}</div>` : ""}${q.items.length ? `<div class="totals"><div class="totalrow"><span>${subtotalLabel}</span><b>${rub(q.subtotal)}</b></div>${isW ? `<div class="totalrow"><span>Доставка</span><b>${state.shipping === "pickup" ? "Самовывоз" : state.address ? rub(q.shipping) : "Не выбрана"}</b></div>` : ""}<div class="totalrow grand"><span>${totalLabel}</span><strong>${rub(q.total)}</strong></div></div>` : ""}${state.order ? `<div class="helper">${icon("book")} ${esc(state.order.ref)} · в журнале менеджера <a class="link" href="/api/tickets/${encodeURIComponent(state.order.ref)}/positions.csv">CSV заявки</a></div>` : ""}</div><div class="source">${icon("sheet")} ${esc(state.catalog_name)} · версия ${state.revision} · учебные цены</div></div></div>`;
  $("#messages").scrollTop = $("#messages").scrollHeight;
  if ($("#openJournal"))
    $("#openJournal").onclick = () => busy(() => selectTab("tickets"));
  document
    .querySelectorAll("[data-action]")
    .forEach((b) => (b.onclick = () => say({ action: b.dataset.action })));
  $("#composer").onsubmit = (e) => {
    e.preventDefault();
    const text = $("#entry").value.trim();
    if (text) say({ text });
  };
  $("#voice").onclick = openVoice;
}
function say(payload) {
  return busy(async () => {
    state = await chat(payload);
    renderDialog();
  });
}
function renderCatalog(filter) {
  let rows = cat.items.filter((i) => filter === "all" || i.scope === filter);
  $("#content").innerHTML =
    `<div class="panel"><div class="toolbar"><h2>${esc(cat.filename)}</h2>${badge("Версия " + cat.revision, "ok")}<select id="filter" aria-label="Раздел прайса"><option value="all">Все разделы</option><option value="wholesale">Опт</option><option value="clinic">Стоматология</option><option value="delivery">Доставка</option></select></div><div class="tablewrap"><table><thead><tr><th>Код</th><th>Наименование</th><th>Ед.</th><th>Цена</th><th>Наличие</th><th>Аналог</th></tr></thead><tbody>${rows.map((i) => `<tr><td>${esc(i.code)}</td><td>${esc(i.name)}</td><td>${esc(i.unit)}</td><td>${rub(i.price)}</td><td>${esc(i.stock)}</td><td>${esc(i.alternative || "—")}</td></tr>`).join("")}</tbody></table></div></div><div class="dlbar"><span>Скачать образец</span><a class="bt" href="/examples/price.xlsx">Excel</a><a class="bt" href="/examples/price.pdf">PDF</a><a class="bt" href="/examples/price_updated.xlsx">Excel с новой ценой</a></div>`;
  $("#filter").value = filter;
  $("#filter").onchange = (e) => renderCatalog(e.target.value);
}
function openImport() {
  showModal(
    `<h2>Загрузить прайс</h2><p>Выберите Excel или текстовый PDF с таблицей по образцу. После загрузки новые расчёты используют этот файл. Незавершённые заявки потребуют повторного согласования.</p><input type="file" id="file" accept=".xlsx,.pdf"><p id="filemsg"></p><button class="bt primary" id="import">Применить прайс</button>`,
  );
  $("#import").onclick = () =>
    busy(async () => {
      const f = $("#file").files[0];
      if (!f) {
        $("#filemsg").textContent = "Выберите файл.";
        return;
      }
      const data = new FormData();
      data.append("file", f);
      try {
        const r = await api("/api/catalog", { method: "POST", body: data });
        $("#modal").close();
        await selectTab("catalog");
        toast("Прайс обновлён · версия " + r.revision);
      } catch (e) {
        $("#filemsg").textContent = e.message;
      }
    });
}
const routes = {
  local: "В журнале",
  sending: "Передаётся",
  sent: "Ответ брокера получен",
  uncertain: "Требует сверки",
  rejected: "Отклонено брокером",
};
function renderTickets() {
  $("#content").innerHTML =
    `<div class="panel"><div class="toolbar"><h2>Подтверждённые обращения</h2>${badge(String(tickets.length), "ok")}</div>${!tickets.length ? '<div class="empty">Журнал пока пуст. Подтвердите заказ или время приёма в тестовом чате.</div>' : `<div class="tablewrap"><table><thead><tr><th>Номер</th><th>Сценарий</th><th>Сумма</th><th>Передача</th><th>Канал</th><th>Детали</th></tr></thead><tbody>${tickets.map((t, i) => `<tr><td>${esc(t.ref)}</td><td>${t.scope === "wholesale" ? "Оптовый заказ" : "Стоматология"}</td><td>${rub(t.quote.total)}</td><td>${badge(routes[t.dispatch] || t.dispatch, "ok")}</td><td>${esc(t.channel)}</td><td><button class="link" data-ticket="${i}">Открыть</button></td></tr>`).join("")}</tbody></table></div>`}</div>`;
  document.querySelectorAll("[data-ticket]").forEach(
    (b) =>
      (b.onclick = () => {
        const t = tickets[Number(b.dataset.ticket)];
        showModal(
          `<h2>${esc(t.ref)}</h2><p>${esc(t.filename)} · версия ${t.revision} · ${esc(t.channel)}</p>${t.quote.items.map((i) => `<div class="summaryitem"><b>${esc(i.name)}</b><div class="details">${esc(i.qty)} ${esc(i.unit)} × ${rub(i.price)} = ${rub(i.total)}</div></div>`).join("")}<p>${t.address ? "Доставка · " + esc(t.address) + " · " + rub(t.quote.shipping) : t.slot ? "Время · " + esc(t.slot) + " МСК" : "Самовывоз"}</p><strong>Итого ${rub(t.quote.total)}</strong>`,
        );
      }),
  );
}
function openVoice() {
  showModal(
    `<h2>Голосовой ввод</h2><p>${voiceOn ? "Запишите до 60 секунд или выберите аудиофайл. Перед отправкой можно проверить расшифровку." : "Русская модель распознавания не подключена. Введите готовую расшифровку для проверки диалога."}</p>${voiceOn ? '<div class="stack"><button class="bt" id="record">Начать запись</button>' + (voiceExample ? '<button class="bt" id="demovoice">Распознать демозапись</button>' : "") + '<input id="audiofile" type="file" accept="audio/*"></div>' : ""}<label for="transcript">Текст расшифровки</label><textarea rows="4" id="transcript" placeholder="Например, тридцать кубов бетона М300"></textarea><button class="bt primary" id="transmit">Передать в диалог</button>`,
  );
  let detected = false;
  const recognize = async (file) => {
    if (!file) return;
    const d = new FormData();
    d.append("file", file, "voice.webm");
    try {
      const r = await api("/api/transcribe", { method: "POST", body: d });
      $("#transcript").value = r.text;
      detected = true;
    } catch (e) {
      toast(e.message);
    }
  };
  if (voiceOn) {
    if (voiceExample)
      $("#demovoice").onclick = async () => {
        const btn = $("#demovoice");
        btn.disabled = true;
        btn.textContent = "Распознаю…";
        try {
          const file = await fetch("/examples/voice_request.ogg");
          if (!file.ok) throw Error("Файл недоступен.");
          await recognize(await file.blob());
        } catch (e) {
          toast(e.message);
        } finally {
          btn.disabled = false;
          btn.textContent = "Распознать демозапись";
        }
      };
    $("#audiofile").onchange = (e) => recognize(e.target.files[0]);
    $("#record").onclick = async () => {
      if (recorder?.state === "recording") {
        recorder.stop();
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: true,
        });
        const local = new MediaRecorder(stream);
        recorder = local;
        let chunks = [];
        local.ondataavailable = (e) => chunks.push(e.data);
        local.onstop = () => {
          stream.getTracks().forEach((t) => t.stop());
          if ($("#modal").open) {
            $("#record").textContent = "Начать запись";
            recognize(new Blob(chunks, { type: local.mimeType }));
          }
        };
        local.start();
        $("#record").textContent = "Остановить запись";
        setTimeout(() => {
          if (local.state === "recording") local.stop();
        }, 59000);
      } catch (e) {
        toast("Микрофон недоступен. Можно выбрать аудиофайл.");
      }
    };
  }
  $("#transmit").onclick = () => {
    const t = $("#transcript").value.trim();
    if (!t) return;
    $("#modal").close();
    say({ text: t, via: detected ? "voice" : "transcript" });
  };
}
$("#modal").addEventListener("close", () => {
  if (recorder?.state === "recording") recorder.stop();
});
document
  .querySelectorAll(".nav")
  .forEach((b) => (b.onclick = () => busy(() => selectTab(b.dataset.tab))));
window.addEventListener("hashchange", () =>
  busy(() => selectTab(location.hash.slice(1))),
);
busy(async () => {
  const status = await api("/api/status");
  voiceOn = status.voice;
  voiceExample = status.voice_example;
  await selectTab(location.hash.slice(1));
});
