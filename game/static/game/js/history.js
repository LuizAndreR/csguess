"use strict";

(() => {
  const root = document.getElementById("main");
  if (!root?.classList.contains("history-mode")) return;
  const $ = id => document.getElementById(id);
  const input = $("player-search"), submit = $("guess-submit"), list = $("suggestions"),
    feedback = $("search-feedback"), message = $("game-message");
  let challenge = null, selected = null, ready = false, sending = false, revealing = false,
    options = [], active = -1, searchVersion = 0, searchController = null,
    debounce = null, loadVersion = 0, retryTimer = null, retryDelay = 5000,
    clockOffset = 0, rolloverRequested = null;
  const regionNames = typeof Intl.DisplayNames === "function" ? new Intl.DisplayNames(["pt-BR"], { type: "region" }) : null;

  // Todo conteúdo da API é texto; nenhuma resposta é inserida como HTML.
  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function imageURL(value) {
    if (!value) return null;
    try {
      const url = new URL(value, window.location.origin);
      return ["https:", "http:"].includes(url.protocol) ? url.href : null;
    } catch { return null; }
  }
  function picture(url, className, width, height, fallback) {
    const img = element("img", className);
    img.alt = "";
    img.width = width;
    img.height = height;
    img.referrerPolicy = "no-referrer";
    img.addEventListener("error", () => {
      if (fallback) img.src = fallback;
      else img.hidden = true;
    }, { once: true });
    img.src = imageURL(url) || fallback;
    return img;
  }
  function identity(player) {
    const group = element("div", "identity"), text = element("div");
    text.append(element("strong", null, player.nick), element("small", null, player.name));
    group.append(picture(player.photo_url, "portrait", 42, 48, root.dataset.playerFallback), text);
    return group;
  }
  function teamMark(team) {
    const mark = element("span", "team-mark");
    const fallback = () => picture(root.dataset.teamFallback, "team-placeholder", 20, 20, null);
    const url = imageURL(team.logo_url);
    if (url) {
      const img = element("img", "history-team-logo");
      img.alt = "";
      img.width = img.height = 28;
      img.referrerPolicy = "no-referrer";
      img.addEventListener("error", () => img.replaceWith(fallback()), { once: true });
      img.src = url;
      mark.append(img);
    } else mark.append(fallback());
    return mark;
  }
  const monthYear = (year, month) => `${String(month).padStart(2, "0")}/${String(year).padStart(4, "0")}`;
  function renderHistory(passages) {
    $("history-list").replaceChildren(...passages.map(passage => {
      const card = element("li", "passage"), head = element("div", "passage-identity"), copy = element("div", "passage-copy");
      copy.append(element("strong", null, passage.team.name));
      if (passage.condition) {
        const key = passage.condition.trim().toLowerCase();
        const label = { inactive: "Banco", loan: "Empréstimo" }[key] || passage.condition;
        copy.append(element("span", "passage-condition", label));
      }
      head.append(teamMark(passage.team), copy);
      const end = passage.is_current ? "Present" : monthYear(passage.end_year, passage.end_month);
      card.append(head, element("p", "passage-period", `${monthYear(passage.start_year, passage.start_month)} — ${end}`));
      return card;
    }));
    $("passage-count").textContent = `${passages.length} ${passages.length === 1 ? "passagem" : "passagens"}`;
    document.querySelector(".history-board").setAttribute("aria-busy", "false");
  }
  function renderGuesses(guesses, attempts) {
    $("guesses").replaceChildren(...[...guesses].sort((a, b) => b.number - a.number).map(guess => {
      const card = element("li", `history-guess ${guess.correct ? "correct" : "incorrect"}`);
      card.value = guess.number;
      card.append(identity(guess.player), element("span", "sr-only", `Tentativa ${guess.number}. ${guess.correct ? "Correta" : "Incorreta"}.`));
      return card;
    }));
    $("attempt-count").textContent = `${attempts} ${attempts === 1 ? "tentativa" : "tentativas"}`;
    $("empty-board").hidden = guesses.length > 0;
  }
  function countries(codes) {
    const group = element("span", "hint-countries");
    for (const original of codes) {
      const code = String(original).toUpperCase();
      let label = code;
      try { label = regionNames?.of(code) || code; } catch { /* Código preservado. */ }
      const item = element("span", "hint-country");
      if (/^[A-Z]{2}$/.test(code)) {
        item.append(picture(`${root.dataset.flagBase}${code.toLowerCase()}.svg`, "hint-flag", 24, 18, null));
      }
      item.append(element("span", null, label));
      group.append(item);
    }
    return group;
  }
  function renderHints() {
    for (const key of ["nationalities", "current_team"]) {
      const hint = challenge?.hints?.[key];
      const button = $(`${key}-button`), value = $(`${key}-value`);
      button.disabled = !ready || sending || revealing || !hint?.available || hint.revealed;
      button.setAttribute("aria-expanded", String(Boolean(hint?.revealed)));
      $(`${key}-status`).textContent = hint?.revealed ? "Dica revelada" : hint?.available ? "Clique para revelar" :
        `Faltam ${hint?.attempts_remaining ?? (key === "nationalities" ? 5 : 10)} erros válidos`;
      value.replaceChildren();
      value.hidden = !hint?.revealed;
      if (hint?.revealed) {
        value.append(element("span", "sr-only", `${key === "nationalities" ? "Nacionalidade" : "Time atual"}: `));
        value.append(key === "nationalities" ? countries(hint.value) : element("span", null, hint.value || "No team"));
      }
    }
  }
  function showVictory(summary) {
    $("victory").hidden = !summary;
    $("victory-summary").textContent = summary ?
      `Você acertou: ${summary.player.nick}, em ${summary.attempts} ${summary.attempts === 1 ? "tentativa" : "tentativas"}. Volte no próximo desafio!` : "";
  }
  function setControls() {
    input.disabled = !ready || sending || revealing || challenge?.state === "completed";
    submit.disabled = input.disabled || !selected;
    $("guess-form").setAttribute("aria-busy", String(sending));
    submit.textContent = sending ? "Enviando…" : "Enviar ↵";
    renderHints();
  }
  async function api(url, init = {}) {
    const controller = new AbortController(), cancel = () => controller.abort();
    if (init.signal?.aborted) cancel();
    else init.signal?.addEventListener("abort", cancel, { once: true });
    const timeout = setTimeout(cancel, 15000);
    try {
      const response = await fetch(url, { credentials: "same-origin", cache: "no-store", ...init, signal: controller.signal });
      const data = await response.json();
      if (!response.ok) {
        const error = new Error(data.error?.message || "Não foi possível concluir. Tente novamente.");
        error.status = response.status;
        error.code = data.error?.code;
        throw error;
      }
      return { data, response };
    } finally {
      clearTimeout(timeout);
      init.signal?.removeEventListener("abort", cancel);
    }
  }
  function closeSuggestions() {
    list.hidden = true;
    active = -1;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }
  function cancelSearch() {
    clearTimeout(debounce);
    searchVersion += 1;
    searchController?.abort();
    options = [];
    closeSuggestions();
    list.replaceChildren();
  }
  function choose(index) {
    const player = options[index];
    if (!player) return;
    selected = player;
    input.value = player.nick;
    cancelSearch();
    feedback.textContent = `${player.nick} selecionado. Envie sua tentativa.`;
    setControls();
    input.focus();
  }
  function highlight(index) {
    active = index;
    [...list.children].forEach((node, i) => node.setAttribute("aria-selected", String(i === index)));
    input.setAttribute("aria-activedescendant", `suggestion-${index}`);
    list.children[index]?.scrollIntoView({ block: "nearest" });
  }
  async function search(query, version) {
    const controller = new AbortController();
    searchController = controller;
    try {
      const url = new URL(root.dataset.searchUrl, window.location.origin);
      url.searchParams.set("q", query);
      const { data } = await api(url, { signal: controller.signal });
      if (version !== searchVersion || !ready || sending || revealing) return;
      options = data.players.slice(0, 10);
      list.replaceChildren(...options.map((player, index) => {
        const option = element("li");
        option.append(identity(player));
        option.id = `suggestion-${index}`;
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", "false");
        option.addEventListener("mousedown", event => event.preventDefault());
        option.addEventListener("click", () => choose(index));
        return option;
      }));
      list.hidden = options.length === 0;
      input.setAttribute("aria-expanded", String(options.length > 0));
      feedback.textContent = options.length ? `${options.length} sugestão(ões). Use as setas e Enter para selecionar.` : "Nenhum jogador encontrado.";
    } catch (error) {
      if (version !== searchVersion) return;
      closeSuggestions();
      feedback.textContent = error.status ? error.message : "Falha ao buscar jogadores. Digite novamente para tentar.";
    }
  }
  input.addEventListener("input", () => {
    selected = null;
    cancelSearch();
    setControls();
    const query = input.value.trim();
    if (query.length < 2) {
      feedback.textContent = "Digite pelo menos dois caracteres.";
      return;
    }
    feedback.textContent = "Buscando jogadores…";
    const version = searchVersion;
    debounce = setTimeout(() => search(query, version), 300);
  });
  input.addEventListener("keydown", event => {
    if (event.key === "Escape") { cancelSearch(); return; }
    if (list.hidden || !options.length) return;
    if (["ArrowDown", "ArrowUp"].includes(event.key)) {
      event.preventDefault();
      highlight(event.key === "ArrowDown" ? (active + 1) % options.length : active <= 0 ? options.length - 1 : active - 1);
    } else if (event.key === "Enter") {
      event.preventDefault();
      choose(active < 0 ? 0 : active);
    }
  });
  document.addEventListener("click", event => { if (!event.target.closest(".searchblock")) closeSuggestions(); });
  input.addEventListener("blur", () => setTimeout(() => { if (!$("guess-form").contains(document.activeElement)) closeSuggestions(); }, 150));

  function scheduleRetry() {
    clearTimeout(retryTimer);
    retryTimer = setTimeout(() => loadState(), retryDelay);
    retryDelay = Math.min(retryDelay * 2, 60000);
  }
  async function loadState(notice = "") {
    const version = ++loadVersion;
    clearTimeout(retryTimer);
    ready = false;
    selected = null;
    cancelSearch();
    setControls();
    $("retry-load").hidden = true;
    message.classList.remove("sr-only");
    message.textContent = notice || "Carregando o desafio…";
    const started = Date.now();
    try {
      const { data, response } = await api(root.dataset.stateUrl);
      if (version !== loadVersion) return;
      const serverTime = Date.parse(response.headers.get("Date"));
      if (Number.isFinite(serverTime)) clockOffset = serverTime - (started + Date.now()) / 2;
      challenge = data;
      ready = true;
      retryDelay = 5000;
      input.value = "";
      feedback.textContent = "Busque pelo nick ou nome e selecione um jogador.";
      $("challenge-label").textContent = `DESAFIO DIÁRIO · HISTÓRICO · ${data.challenge_date.split("-").reverse().join("/")}`;
      renderHistory(data.history);
      renderGuesses(data.guesses, data.attempts);
      showVictory(data.victory);
      message.textContent = notice || "";
      setControls();
      tick();
      if (Date.parse(data.next_rollover) <= Date.now() + clockOffset) {
        ready = false;
        setControls();
        scheduleRetry();
      }
    } catch (error) {
      if (version !== loadVersion) return;
      ready = false;
      setControls();
      message.textContent = error.status ? error.message : "Não foi possível carregar o desafio. Verifique sua conexão.";
      $("retry-load").hidden = false;
      scheduleRetry();
    }
  }
  function post(url, body) {
    return api(url, {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": $("guess-form").querySelector("[name=csrfmiddlewaretoken]").value },
      body: JSON.stringify(body)
    });
  }
  async function recover(error) {
    if (["challenge_changed", "session_required", "match_completed", "duplicate_guess"].includes(error.code) || !error.status || error.status >= 500) {
      await loadState(error.status ? error.message : "Conferindo o progresso após uma falha de conexão.");
    } else {
      message.classList.remove("sr-only");
      message.textContent = error.message + (error.code === "csrf_failed" ? " Recarregue esta página." : "");
    }
  }
  function scrollToFirstAttempt() {
    // Mantém a busca no topo e abre espaço para o primeiro resultado abaixo.
    const top = window.scrollY + document.querySelector(".searchblock").getBoundingClientRect().top - 24;
    window.scrollTo({
      top: Math.max(0, top),
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"
    });
  }
  $("guess-form").addEventListener("submit", async event => {
    event.preventDefault();
    tick();
    if (!selected || !ready || sending || revealing || challenge?.state === "completed") return;
    const player = selected, currentDate = challenge.challenge_date, version = loadVersion,
      firstAttempt = challenge.attempts === 0;
    sending = true;
    cancelSearch();
    setControls();
    try {
      const { data } = await post(root.dataset.guessUrl, { player_id: player.id, challenge_date: currentDate });
      if (version !== loadVersion) return;
      // GET reconstitui a lista e os contadores; não há uma segunda contagem local.
      await loadState();
      if (ready) {
        message.classList.add("sr-only");
        message.textContent = data.correct ? "Partida concluída!" : `Tentativa ${data.number} registrada.`;
        if (firstAttempt && data.number === 1 && challenge.challenge_date === currentDate) {
          requestAnimationFrame(scrollToFirstAttempt);
        }
      }
    } catch (error) {
      if (version === loadVersion) await recover(error);
    } finally {
      sending = false;
      setControls();
      if (!input.disabled) input.focus({ preventScroll: true });
    }
  });
  for (const key of ["nationalities", "current_team"]) {
    $(`${key}-button`).addEventListener("click", async () => {
      tick();
      if (!ready || sending || revealing || !challenge.hints[key].available || challenge.hints[key].revealed) return;
      const version = loadVersion, currentDate = challenge.challenge_date;
      revealing = true;
      cancelSearch();
      setControls();
      try {
        const { data } = await post(root.dataset.hintUrl, { hint: key, challenge_date: currentDate });
        if (version !== loadVersion) return;
        challenge.hints = data.hints;
      } catch (error) {
        if (version === loadVersion) await recover(error);
      } finally {
        revealing = false;
        setControls();
      }
    });
  }
  function tick() {
    if (!challenge) return;
    const seconds = Math.max(0, Math.ceil((Date.parse(challenge.next_rollover) - Date.now() - clockOffset) / 1000));
    $("countdown").textContent = [Math.floor(seconds / 3600), Math.floor(seconds % 3600 / 60), seconds % 60].map(v => String(v).padStart(2, "0")).join(":");
    if (seconds === 0 && rolloverRequested !== challenge.next_rollover) {
      rolloverRequested = challenge.next_rollover;
      ready = false;
      selected = null;
      cancelSearch();
      renderHistory([]);
      renderGuesses([], 0);
      showVictory(null);
      challenge.hints = {};
      setControls();
      loadState("Um novo dia começou. Carregando o desafio…");
    }
  }
  $("retry-load").addEventListener("click", () => loadState());
  const dialog = $("help-dialog");
  $("help-open").addEventListener("click", () => dialog.showModal());
  $("help-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", event => {
    if (event.target !== dialog) return;
    const b = dialog.getBoundingClientRect();
    if (event.clientX < b.left || event.clientX > b.right || event.clientY < b.top || event.clientY > b.bottom) dialog.close();
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
  window.addEventListener("online", () => { if (!ready) loadState(); });
  setInterval(tick, 1000);
  loadState();
})();
