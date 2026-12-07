const app = document.querySelector("#app");
const dialog = document.querySelector("#bank-dialog");
const mobileDialog = document.querySelector("#mobile-dialog");
const dialogForm = document.querySelector("#bank-form");
const dialogFields = document.querySelector("#dialog-fields");
const dialogError = document.querySelector("#dialog-error");
const toast = document.querySelector("#toast");

const state = {
  meta: null,
  session: null,
  quizSelected: null,
  timerId: null,
  timerSubmitting: false,
  answerCardOpen: false,
  setup: {
    mode: "pinyin",
    count: 10,
    words: 2,
    weeks: [],
    delivery: "exam",
  },
  wrongbook: {
    tab: "pinyin",
    items: { pinyin: [], glyph: [] },
    search: "",
  },
  bank: {
    kind: "pinyin",
    q: "",
    week: "",
    status: "all",
    page: 1,
    data: null,
  },
  bankDialog: {
    kind: "pinyin",
    item: null,
    mode: "add",
  },
  mobileAccessUrl: "",
  toastTimer: null,
};

const modeMeta = {
  pinyin: {
    title: "字音练习",
    eyebrow: "PRONUNCIATION",
    description: "辨认多音字在当前词语中的读音。",
  },
  glyph: {
    title: "字形练习",
    eyebrow: "CHARACTER FORM",
    description: "从形近字中找出唯一书写完全正确的一组。",
  },
  mixed: {
    title: "混合练习",
    eyebrow: "MIXED PAPER",
    description: "字音题和字形题等量混合，重新打乱顺序。",
  },
  wrong_pinyin: {
    title: "字音错题复习",
    eyebrow: "CORRECTION BOOK",
    description: "逐条重做曾选错的读音词条。",
  },
  wrong_glyph: {
    title: "字形错题复习",
    eyebrow: "CORRECTION BOOK",
    description: "逐条重做曾选错的字形词条。",
  },
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function showToast(message) {
  toast.textContent = message;
  toast.classList.add("is-visible");
  window.clearTimeout(state.toastTimer);
  state.toastTimer = window.setTimeout(() => {
    toast.classList.remove("is-visible");
  }, 2400);
}

async function api(path, options = {}) {
  const config = {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const response = await fetch(path, config);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(payload.error || `请求失败（${response.status}）`);
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  return payload;
}

function stopQuizTimer() {
  if (state.timerId) {
    window.clearInterval(state.timerId);
    state.timerId = null;
  }
}

function quizElapsedSeconds() {
  if (!state.session?.created_at) return 0;
  return Math.max(
    0,
    Math.floor((Date.now() - Date.parse(state.session.created_at)) / 1000)
  );
}

function formatClock(totalSeconds) {
  const seconds = Math.max(0, Math.round(Number(totalSeconds) || 0));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = seconds % 60;
  if (hours) {
    return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
  }
  return `${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
}

function quizTimerValue() {
  const elapsed = quizElapsedSeconds();
  if (state.session?.delivery === "exam") {
    return Math.max(0, state.session.total * 60 - elapsed);
  }
  return elapsed;
}

function updateQuizTimer() {
  const value = quizTimerValue();
  document.querySelectorAll("[data-quiz-timer]").forEach((node) => {
    node.textContent = formatClock(value);
  });
  document.querySelectorAll("[data-timer-label]").forEach((node) => {
    node.textContent = state.session?.delivery === "exam" ? "剩余" : "用时";
  });
}

function startQuizTimer() {
  stopQuizTimer();
  updateQuizTimer();
  state.timerSubmitting = false;
  state.timerId = window.setInterval(async () => {
    if (!state.session || location.hash !== "#quiz") {
      stopQuizTimer();
      return;
    }
    updateQuizTimer();
    if (
      state.session.delivery === "exam" &&
      quizTimerValue() === 0 &&
      !state.timerSubmitting
    ) {
      state.timerSubmitting = true;
      await submitExamSession(true);
    }
  }, 1000);
}

function loading() {
  app.innerHTML = '<div class="loading">正在翻开复习册</div>';
}

function renderError(message) {
  app.innerHTML = `
    <div class="page">
      <section class="paper-shell">
        <div class="paper-content empty-state">
          <div>
            <div class="empty-state-mark">!</div>
            <h2>这一页暂时打不开</h2>
            <p>${escapeHtml(message)}</p>
            <button class="btn btn-primary" data-route="home">返回复习卷</button>
          </div>
        </div>
      </section>
    </div>`;
}

async function loadMeta() {
  state.meta = await api("/api/meta");
}

function go(route) {
  if (location.hash === `#${route}`) {
    routePage();
    return;
  }
  location.hash = route;
}

function setNav(section) {
  const desktopSection = {
    home: "home",
    pinyin: "home",
    glyph: "home",
    mixed: "home",
    wrong: "wrongbook",
    wrongbook: "wrongbook",
    bank: "bank",
  }[section] || "home";
  const mobileSection = {
    home: "home",
    pinyin: "pinyin",
    glyph: "glyph",
    mixed: "home",
    wrong: "wrong",
    wrongbook: "wrong",
    bank: "bank",
  }[section] || "home";
  document.querySelectorAll(".top-nav a").forEach((link) => {
    if (link.getAttribute("href") === `#${desktopSection}`) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  });
  document.querySelectorAll(".mobile-dock a").forEach((link) => {
    if (link.dataset.mobileNav === mobileSection) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  });
}

function renderHome() {
  setNav("home");
  document.title = "辨字册 · 字音字形复习";
  const counts = state.meta.counts;
  const active = Boolean(state.meta.active_session);
  app.innerHTML = `
    <div class="page">
      <section class="paper-shell">
        <div class="paper-content home-hero">
          <div class="hero-copy">
            <span class="eyebrow">初中语文 · 字音字形</span>
            <h1 class="hero-title">辨清一字，<br><em>稳住一分。</em></h1>
            <p class="hero-lede">
              从 ${counts.pinyin_chars} 个多音字、${counts.glyph_groups} 组形近字中随机组卷。
              模拟考试统一交卷批改，练习模式即时核对；每道错题都会留下修正记录。
            </p>
            <div class="hero-actions">
              <button class="btn btn-accent" data-route="setup/pinyin">开始一组字音</button>
              <button class="btn btn-ghost" data-route="setup/mixed">进入混合练习</button>
            </div>
            ${active ? `
              <div class="resume-banner">
                <div><strong>上次练习还没做完。</strong> 进度已保存在本机，可从这里继续。</div>
                <button class="btn btn-primary" data-action="resume">继续上次</button>
              </div>` : ""}
          </div>
          <aside class="specimen" aria-label="示例题">
            <div class="specimen-head">
              <strong>字音 · 第一题</strong>
              <span>NO. 01 / 10</span>
            </div>
            <p class="specimen-question">下列词语中，加点“便”的读音全部正确的一项是</p>
            <div class="specimen-options">
              <div class="specimen-option">A. <span class="underline-red">便</span>宜（biàn）　方便（pián）</div>
              <div class="specimen-option is-right">B. <span class="underline-red">便</span>利（biàn）　<span class="underline-red">便</span>宜（pián）</div>
              <div class="specimen-option">C. <span class="underline-red">便</span>当（pián）　大腹<span class="underline-red">便</span>便（biàn）</div>
              <div class="specimen-option">D. <span class="underline-red">便</span>捷（pián）　<span class="underline-red">便</span>宜行事（pián）</div>
            </div>
            <span class="specimen-note">先作答，再核对。</span>
          </aside>
        </div>
      </section>

      <section class="content-section" aria-labelledby="modules-title">
        <div class="section-head">
          <div>
            <span class="eyebrow">PRACTICE INDEX</span>
            <h2 id="modules-title">今天做哪一页？</h2>
          </div>
          <p>默认 10 题，可设置 2–4 个词一组；所有题目由已启用词条随机组成。</p>
        </div>
        <div class="module-grid">
          <article class="module-card">
            <div class="module-topline">
              <span class="module-index">01 / 读音</span>
              <span class="module-meta">${counts.pinyin_words} 条字音词</span>
            </div>
            <div>
              <h3>字音</h3>
              <p>看词语中的多音字标注，选出整组读音完全正确的选项。</p>
            </div>
            <div class="module-footer">
              <span class="module-stat">${counts.pinyin_chars} 个多音字</span>
              <button class="module-start" data-route="setup/pinyin" aria-label="开始字音练习">→</button>
            </div>
          </article>
          <article class="module-card">
            <div class="module-topline">
              <span class="module-index">02 / 笔画</span>
              <span class="module-meta">${counts.glyph_words} 条字形词</span>
            </div>
            <div>
              <h3>字形</h3>
              <p>每组只有一个选项没有借用任何形近字，逐项辨清。</p>
            </div>
            <div class="module-footer">
              <span class="module-stat">${counts.glyph_groups} 组形近字</span>
              <button class="module-start" data-route="setup/glyph" aria-label="开始字形练习">→</button>
            </div>
          </article>
          <article class="module-card">
            <div class="module-topline">
              <span class="module-index">03 / 合卷</span>
              <span class="module-meta">50 / 50</span>
            </div>
            <div>
              <h3>混合</h3>
              <p>字音与字形各占一半，题型交错，练习在两种线索间切换。</p>
            </div>
            <div class="module-footer">
              <span class="module-stat">两种题型随机排卷</span>
              <button class="module-start" data-route="setup/mixed" aria-label="开始混合练习">→</button>
            </div>
          </article>
          <article class="module-card module-wrong">
            <div class="module-topline">
              <span class="module-index">04 / 订正</span>
              <span class="module-meta">${counts.wrong_pinyin + counts.wrong_glyph} 条待复习</span>
            </div>
            <div>
              <h3>错题本</h3>
              <p>字音与字形分册记录；连续两次答对后标记掌握，历史仍保留。</p>
            </div>
            <div class="module-footer">
              <span class="module-stat">字音 ${counts.wrong_pinyin} · 字形 ${counts.wrong_glyph}</span>
              <button class="module-start" data-route="wrongbook" aria-label="打开错题本">→</button>
            </div>
          </article>
        </div>
      </section>
    </div>`;
}

function renderSetup(mode) {
  setNav(
    mode.startsWith("wrong_")
      ? "wrong"
      : mode === "glyph"
        ? "glyph"
        : mode === "mixed"
          ? "mixed"
          : "pinyin"
  );
  const info = modeMeta[mode];
  if (!info) {
    go("home");
    return;
  }
  const isWrong = mode.startsWith("wrong_");
  const kind = mode === "wrong_glyph" ? "glyph" : "pinyin";
  const defaultCount = isWrong
    ? Math.max(1, Math.min(10, state.meta.counts[`wrong_${kind}`]))
    : 10;
  state.setup = {
    mode,
    count: defaultCount,
    words: 2,
    weeks: [],
    delivery: "exam",
  };
  document.title = `${info.title}设置 · 辨字册`;
  const maxWeek =
    mode === "glyph" || mode === "wrong_glyph"
      ? state.meta.glyph_weeks
      : state.meta.pinyin_weeks;
  const weeks = Array.from({ length: maxWeek }, (_, index) => index + 1);

  app.innerHTML = `
    <div class="page">
      <button class="back-link" data-route="${isWrong ? "wrongbook" : "home"}">← 返回${isWrong ? "错题本" : "复习卷"}</button>
      <header class="page-head">
        <div>
          <span class="eyebrow">${info.eyebrow}</span>
          <h1>${info.title}</h1>
          <p>${info.description} 可选择计时考试或即时练习；中途退出会保存进度。</p>
        </div>
        <span class="module-index">SETUP / 本次组卷</span>
      </header>
      <div class="setup-layout">
        <section class="paper-shell">
          <div class="paper-content setup-main">
            <div class="form-stack">
              <div class="form-row">
                <div class="form-label">
                  <strong>题目数量</strong>
                  <span>默认 10 道</span>
                </div>
                <div>
                  <label class="field">
                    <span>本次练习共做几题</span>
                    <input class="text-input number-input" id="setup-count" type="number"
                           min="1" max="50" value="${defaultCount}" inputmode="numeric">
                  </label>
                  <p class="form-hint">上限 50 道；题库不能组成完整选项时会自动减少并提示。</p>
                </div>
              </div>

              <div class="form-row">
                <div class="form-label">
                  <strong>作答方式</strong>
                  <span>计时考试或即时核对</span>
                </div>
                <div>
                  <div class="segmented" role="group" aria-label="作答方式">
                    <button type="button" data-action="setup-delivery" data-value="exam"
                            aria-pressed="true">模拟考试</button>
                    <button type="button" data-action="setup-delivery" data-value="practice"
                            aria-pressed="false">练习模式</button>
                  </div>
                  <p class="form-hint">考试模式每题 1 分钟、交卷后统一批改；练习模式选择后立即核对。</p>
                </div>
              </div>

              <div class="form-row">
                <div class="form-label">
                  <strong>每项词数</strong>
                  <span>ABCD 每行保持一致</span>
                </div>
                <div>
                  <div class="segmented" role="group" aria-label="每个选项的词语数量">
                    ${[2, 3, 4].map((size) => `
                      <button type="button" data-action="setup-words" data-value="${size}"
                              aria-pressed="${size === 2}">${size} 词</button>
                    `).join("")}
                  </div>
                  <p class="form-hint">每个错误选项只设置一个错误词，其余词保持正确。</p>
                </div>
              </div>

              <div class="form-row">
                <div class="form-label">
                  <strong>学习周</strong>
                  <span>不选即复习全库</span>
                </div>
                <div>
                  <div class="week-tools">
                    <button type="button" class="text-link" data-action="weeks-all">全选</button>
                    <button type="button" class="text-link" data-action="weeks-none">清空</button>
                    <span>共 ${maxWeek} 周</span>
                  </div>
                  <div class="week-grid" aria-label="选择学习周">
                    ${weeks.map((week) => `
                      <button type="button" class="week-chip" data-action="setup-week"
                              data-value="${week}" aria-pressed="false">${week}</button>
                    `).join("")}
                  </div>
                </div>
              </div>
            </div>
            <div class="setup-actions">
              <button class="btn btn-accent" data-action="start-session">开始</button>
              <button class="btn btn-ghost" data-route="${isWrong ? "wrongbook" : "home"}">取消</button>
            </div>
          </div>
        </section>
        <aside class="setup-aside">
          <span class="eyebrow">答题规则</span>
          <h2>先判断，再批改</h2>
          <ul class="rule-list">
            <li>模拟考试可自由改选、跳题，交卷后统一判分。</li>
            <li>练习模式选择后立即核对，并标出正确项与错项。</li>
            <li>每个错误项只含一个错词，解析会逐一修改。</li>
            <li>同一套题不会重复使用同一个测试词。</li>
            <li>错题立即进入对应错题本，不用另外抄写。</li>
          </ul>
        </aside>
      </div>
    </div>`;
}

function tokenHtml(token, kind) {
  const word = String(token.word || "");
  const target = String(token.target || "");
  const position = word.indexOf(target);
  let markedWord = escapeHtml(word);
  if (kind === "pinyin" && position >= 0) {
    const before = escapeHtml(word.slice(0, position));
    const after = escapeHtml(word.slice(position + target.length));
    markedWord = `${before}<span class="target-char">${escapeHtml(target)}</span>${after}`;
  }
  return `
    <span class="token">
      <span class="token-word">${markedWord}</span>
      ${kind === "pinyin" ? `<span class="token-reading">${escapeHtml(token.reading)}</span>` : ""}
    </span>`;
}

function impactTokenHtml(token, kind) {
  return tokenHtml(token, kind);
}

function renderQuiz() {
  stopQuizTimer();
  setNav(
    state.session?.mode?.startsWith("wrong")
      ? "wrong"
      : state.session?.mode === "glyph"
        ? "glyph"
        : state.session?.mode === "pinyin"
          ? "pinyin"
          : "home"
  );
  const session = state.session;
  if (!session) {
    go("home");
    return;
  }
  if (session.status === "completed") {
    renderSummary();
    return;
  }
  if (session.status !== "active" || !session.question) {
    go("home");
    return;
  }

  const question = session.question;
  const feedback = session.feedback;
  const current = session.current_index + 1;
  const total = session.total;
  const info = modeMeta[session.mode] || modeMeta.pinyin;
  const delivery = session.delivery || "practice";
  const checked = delivery === "practice" && Boolean(feedback);
  const selected =
    feedback?.selected ??
    session.selections?.[String(session.current_index)] ??
    null;
  const answered = Object.keys(session.selections || {}).length;
  const maxOptionTokens = Math.max(
    ...question.options.map((option) => option.tokens.length)
  );
  state.quizSelected = selected;
  document.title = `第 ${current} / ${total} 题 · 辨字册`;
  state.answerCardOpen = false;

  app.innerHTML = `
    <div class="page quiz-page exam-page">
      <header class="exam-page-head">
        <button class="back-link" type="button" data-action="save-exit">← 保存并退出</button>
        <div class="exam-page-head__copy">
          <span class="eyebrow">${delivery === "exam" ? "MOCK EXAM" : "PRACTICE"}</span>
          <strong>${info.title}</strong>
        </div>
        <div class="exam-clock">
          <span data-timer-label>${delivery === "exam" ? "剩余" : "用时"}</span>
          <strong data-quiz-timer>${formatClock(quizTimerValue())}</strong>
        </div>
        <button class="btn btn-quiet exam-answer-trigger" type="button"
                data-action="toggle-answer-card">答题卡</button>
      </header>

      <div class="exam-mode-layout">
        <section class="paper-shell exam-question-shell">
          <div class="question-paper exam-question-paper">
            <div class="question-meta">
              <span class="question-number">${String(current).padStart(2, "0")}</span>
              <span>第 ${current} / ${total} 题 · ${question.kind === "pinyin" ? "字音" : "字形"}</span>
              <span class="practice-status">${delivery === "exam" ? "交卷后批改" : checked ? "已核对" : "选择后核对"}</span>
            </div>
            <div class="exam-progress" aria-hidden="true">
              <span style="width:${Math.round((current / total) * 100)}%"></span>
            </div>
            <h1 class="question-prompt">${escapeHtml(question.prompt)}</h1>
            <div class="option-list${maxOptionTokens >= 3 ? " option-list--long" : ""}"
                 role="radiogroup" aria-label="答案选项">
              ${question.options.map((option, index) => {
                let optionClass = "";
                if (checked) {
                  if (index === feedback.correct_index) {
                    optionClass = " is-correct";
                  } else if (index === feedback.selected) {
                    optionClass = " is-selected-wrong";
                  } else {
                    optionClass = " is-muted";
                  }
                } else if (index === selected) {
                  optionClass = " is-selected";
                }
                return `
                  <button type="button" class="option-button${optionClass}"
                          data-action="select-option" data-value="${index}"
                          role="radio" aria-checked="${index === selected}"
                          ${checked ? "disabled" : ""}>
                    <span class="option-letter">${option.letter}</span>
                    <span class="option-tokens">
                      ${option.tokens.map((token) => impactTokenHtml(token, question.kind)).join("")}
                    </span>
                  </button>`;
              }).join("")}
            </div>
            ${checked ? renderFeedback(feedback) : ""}
            <div class="question-actions exam-question-actions">
              <button class="btn btn-ghost" type="button" data-action="previous-question"
                      ${session.current_index === 0 ? "disabled" : ""}>上一题</button>
              <button class="btn btn-accent" type="button" data-action="next-question">
                ${current === total ? (delivery === "practice" ? "结束练习" : "提交试卷") : "下一题"}
              </button>
            </div>
          </div>
        </section>

        <aside class="exam-answer-card" id="exam-answer-card" aria-label="答题卡">
          <button class="exam-answer-card__close" type="button"
                  data-action="toggle-answer-card">收起答题卡</button>
          <div class="exam-answer-card__head">
            <div>
              <span>本卷进度</span>
              <strong>${answered} / ${total}</strong>
            </div>
            <div class="exam-clock exam-clock--card">
              <span data-timer-label>${delivery === "exam" ? "剩余" : "用时"}</span>
              <strong data-quiz-timer>${formatClock(quizTimerValue())}</strong>
            </div>
          </div>
          <div class="exam-answer-card__legend">
            <span><i class="legend-dot answered"></i>已答</span>
            <span><i class="legend-dot current"></i>当前</span>
            <span><i class="legend-dot"></i>未答</span>
          </div>
          <div class="exam-answer-grid" aria-label="题目导航">
            ${session.questions.map((item, index) => {
              const isAnswered = session.selections?.[String(index)] != null;
              const isCurrent = index === session.current_index;
              return `
                <button type="button"
                        class="exam-answer-number${isAnswered ? " is-answered" : ""}${isCurrent ? " is-current" : ""}"
                        data-action="go-question" data-value="${index}"
                        aria-label="第 ${index + 1} 题，${isAnswered ? "已作答" : "未作答"}">
                  ${index + 1}
                </button>`;
            }).join("")}
          </div>
          <div class="exam-answer-card__footer">
            <button class="btn btn-ghost btn-block" type="button" data-action="save-exit">保存并退出</button>
            <button class="btn btn-accent btn-block" type="button" data-action="submit-exam">
              ${delivery === "practice" ? "结束练习" : "提交试卷"}
            </button>
          </div>
        </aside>
      </div>
      <button class="exam-answer-scrim" type="button" data-action="toggle-answer-card"
              aria-label="关闭答题卡" hidden></button>
    </div>`;

  const questionPaper = app.querySelector(".question-paper");
  if (questionPaper) questionPaper.scrollTop = 0;
  startQuizTimer();
}

function renderFeedback(feedback) {
  const correct = Boolean(feedback.correct);
  return `
    <div class="feedback-panel exam-feedback ${correct ? "is-correct" : "is-wrong"}" id="feedback-panel">
      <div class="feedback-head">
        <div class="feedback-symbol">${correct ? "✓" : "×"}</div>
        <div>
          <h2 class="feedback-title">${correct ? "回答正确" : "回答错误"}</h2>
          <p class="feedback-subtitle">
            正确答案：${escapeHtml(feedback.correct_text)}
          </p>
        </div>
      </div>
      <div class="explanation-block">
        <h3>错项修正</h3>
        <ul class="explanation-list">
          ${feedback.explanations.map((item) => `
            <li class="explanation-item">
              <span class="explanation-letter">${item.option}</span>
              <div>
                ${escapeHtml(item.message)}
                ${item.note ? `<small>教材说明：${escapeHtml(item.note)}</small>` : ""}
              </div>
            </li>
          `).join("")}
        </ul>
      </div>
    </div>`;
}

function renderSummary() {
  const session = state.session;
  if (!session || !session.summary) {
    go("home");
    return;
  }
  setNav(
    session.mode.includes("wrong")
      ? "wrong"
      : session.mode === "glyph"
        ? "glyph"
        : session.mode === "pinyin"
          ? "pinyin"
          : "home"
  );
  const summary = session.summary;
  document.title = `练习批改 · ${summary.score} 分 · 辨字册`;
  app.innerHTML = `
    <div class="page summary-wrap">
      <button class="back-link" data-route="home">← 返回复习卷</button>
      <section class="paper-shell">
        <div class="report-paper">
          <header class="report-top">
            <div>
              <span class="eyebrow">PRACTICE REPORT</span>
              <h1>本次练习批改</h1>
              <p class="hero-lede">${escapeHtml(session.mode_label)} · 共 ${summary.total} 题</p>
            </div>
            <div class="score-stamp" aria-label="得分 ${summary.score}">
              ${summary.score}<small>整卷得分</small>
            </div>
          </header>
          <div class="summary-metrics">
            <div class="metric"><strong>${summary.correct}</strong><span>答对题数</span></div>
            <div class="metric"><strong>${summary.wrong}</strong><span>需要订正</span></div>
            <div class="metric"><strong>${summary.score}%</strong><span>正确率</span></div>
          </div>
          <h2>逐题记录</h2>
          <div class="result-details">
            ${summary.details.map((item) => `
              <div class="result-row">
                <span class="result-state ${item.correct ? "ok" : "bad"}">
                  ${item.correct ? "√" : "×"}
                </span>
                <span>${String(item.index).padStart(2, "0")} · ${item.kind}</span>
                <span class="result-answer">
                  ${item.correct
                    ? `选择：${escapeHtml(item.selected_text)}`
                    : `选择：${escapeHtml(item.selected_text)}<br>应改为：${escapeHtml(item.correct_text)}`}
                </span>
              </div>
            `).join("")}
          </div>
          <div class="summary-actions">
            <button class="btn btn-accent" data-action="summary-again">再做一组</button>
            <button class="btn btn-ghost" data-route="wrongbook">查看错题本</button>
            <button class="btn btn-ghost" data-route="home">返回首页</button>
            <button class="btn btn-ghost" data-action="summary-review" data-value="wrong" aria-controls="summary-review">查看所有错题</button>
            <button class="btn btn-ghost" data-action="summary-review" data-value="all" aria-controls="summary-review">查看所有题目</button>
          </div>
          <section id="summary-review" class="summary-review" aria-labelledby="summary-review-title" hidden></section>
        </div>
      </section>
    </div>`;
  loadMeta().catch(() => {});
}

async function loadWrongbook() {
  const [pinyin, glyph] = await Promise.all([
    api("/api/wrongs?kind=pinyin"),
    api("/api/wrongs?kind=glyph"),
  ]);
  state.wrongbook.items.pinyin = pinyin.items;
  state.wrongbook.items.glyph = glyph.items;
}

function showSummaryReview(wrongOnly) {
  const { questions, summary } = state.session;
  const items = wrongOnly ? summary.details.filter((item) => !item.correct) : summary.details;
  const review = app.querySelector("#summary-review");
  review.innerHTML = `
    <h2 id="summary-review-title" tabindex="-1">${wrongOnly ? "本次错题" : "本次全部题目"} · 共 ${items.length} 题</h2>
    ${items.length ? items.map((item) => {
      const question = questions[item.index - 1];
      return `
        <article class="summary-review-question">
          <h3>第 ${item.index} 题 · ${item.kind} · ${item.correct ? "答对" : "需订正"}</h3>
          <p>${escapeHtml(item.prompt)}</p>
          ${question.options.map((option) => `
            <div class="option-tokens">
              <strong>${escapeHtml(option.letter)}.</strong>
              ${option.tokens.map((token) => tokenHtml(token, question.kind)).join("")}
            </div>
          `).join("")}
          <p>你的选择：${escapeHtml(item.selected_text)}<br>正确答案：${escapeHtml(item.correct_text)}</p>
        </article>`;
    }).join("") : "<p>本次没有错题。</p>"}`;
  review.hidden = false;
  review.querySelector("h2").focus();
}

function renderWrongbook() {
  setNav("wrong");
  document.title = "错题本 · 辨字册";
  const tab = state.wrongbook.tab;
  const items = state.wrongbook.items[tab] || [];
  const filtered = items.filter((item) => {
    const haystack = `${item.wrong_text} ${item.correct_text} ${item.note}`.toLowerCase();
    return haystack.includes(state.wrongbook.search.toLowerCase());
  });
  const pinyinCount = state.wrongbook.items.pinyin.length;
  const glyphCount = state.wrongbook.items.glyph.length;
  app.innerHTML = `
    <div class="page">
      <header class="page-head">
        <div>
          <span class="eyebrow">CORRECTION BOOK</span>
          <h1>错题本</h1>
          <p>按具体错词保存。连续两次答对后标记掌握，历史仍留在记录中。</p>
        </div>
        <span class="module-index">${pinyinCount + glyphCount} 条待复习</span>
      </header>
      <div class="wrong-tabs" role="tablist" aria-label="错题类型">
        <button class="tab-button" role="tab" data-action="wrong-tab"
                data-value="pinyin" aria-selected="${tab === "pinyin"}">
          字音错题 · ${pinyinCount}
        </button>
        <button class="tab-button" role="tab" data-action="wrong-tab"
                data-value="glyph" aria-selected="${tab === "glyph"}">
          字形错题 · ${glyphCount}
        </button>
      </div>
      <section class="paper-shell">
        <div class="notebook-paper">
          <div class="wrong-toolbar">
            <label class="field search-field">
              <span>在错题中查找</span>
              <input class="text-input" id="wrong-search" type="search"
                     value="${escapeHtml(state.wrongbook.search)}" placeholder="输入词语、正确写法或说明">
            </label>
            <button class="btn btn-accent" data-action="wrong-start"
                    ${items.length ? "" : "disabled"}>
              开始${tab === "pinyin" ? "字音" : "字形"}错题复习
            </button>
          </div>
          ${filtered.length ? `
            <div class="wrong-list">
              ${filtered.map((item) => `
                <article class="wrong-row">
                  <div class="wrong-main">
                    <strong>
                      ${tab === "pinyin"
                        ? `${escapeHtml(item.word)}中的“${escapeHtml(item.target)}”`
                        : `${escapeHtml(item.wrong_text)} <span aria-hidden="true">→</span> ${escapeHtml(item.correct_text)}`}
                    </strong>
                    <p>
                      ${tab === "pinyin"
                        ? `读音 ${escapeHtml(item.wrong_text)} → ${escapeHtml(item.correct_text)} · `
                        : ""}
                      ${item.source_text} · 第 ${item.week || "自建"} 周
                      ${item.note ? ` · ${escapeHtml(item.note)}` : ""}
                    </p>
                  </div>
                  <span class="wrong-count">错 ${item.wrong_count} 次<br>连对 ${item.correct_streak} 次</span>
                  <div class="wrong-actions">
                    <button class="btn btn-quiet" data-action="wrong-master" data-id="${item.id}">标记掌握</button>
                    <button class="btn btn-quiet btn-danger" data-action="wrong-delete" data-id="${item.id}">删除</button>
                  </div>
                </article>
              `).join("")}
            </div>` : `
            <div class="empty-state">
              <div>
                <div class="empty-state-mark">净</div>
                <h2>${items.length ? "没有找到匹配的错题" : `还没有${tab === "pinyin" ? "字音" : "字形"}错题`}</h2>
                <p>${items.length ? "换一个关键词试试。" : "先去完成一组练习；选错的词会自动出现在这里。"}</p>
                ${items.length ? "" : `<button class="btn btn-primary" data-route="setup/${tab}">开始练习</button>`}
              </div>
            </div>`}
        </div>
      </section>
    </div>`;
}

async function loadBank() {
  const params = new URLSearchParams({
    kind: state.bank.kind,
    q: state.bank.q,
    week: state.bank.week,
    status: state.bank.status,
    page: state.bank.page,
  });
  state.bank.data = await api(`/api/bank?${params}`);
}

function renderBank() {
  setNav("bank");
  document.title = "词库 · 辨字册";
  const data = state.bank.data;
  if (!data) {
    loading();
    return;
  }
  const kind = state.bank.kind;
  app.innerHTML = `
    <div class="page">
      <header class="page-head">
        <div>
          <span class="eyebrow">WORD LEDGER</span>
          <h1>词库</h1>
          <p>查看扫描材料词条，也可以新增、修改、停用或删除自己的词语。</p>
        </div>
        <button class="btn btn-accent" data-action="bank-add">新增词条</button>
      </header>
      <div class="bank-toolbar">
        <label class="field">
          <span>类型</span>
          <select class="select-input" id="bank-kind">
            <option value="pinyin" ${kind === "pinyin" ? "selected" : ""}>字音</option>
            <option value="glyph" ${kind === "glyph" ? "selected" : ""}>字形</option>
          </select>
        </label>
        <label class="field search-field">
          <span>查找</span>
          <input class="text-input" id="bank-search" type="search"
                 value="${escapeHtml(state.bank.q)}" placeholder="词语、目标字或读音">
        </label>
        <label class="field">
          <span>学习周</span>
          <select class="select-input" id="bank-week">
            <option value="">全部</option>
            ${Array.from({ length: state.meta.weeks }, (_, index) => index + 1)
              .map((week) => `<option value="${week}" ${String(week) === String(state.bank.week) ? "selected" : ""}>第 ${week} 周</option>`)
              .join("")}
          </select>
        </label>
        <label class="field">
          <span>状态</span>
          <select class="select-input" id="bank-status">
            <option value="all" ${state.bank.status === "all" ? "selected" : ""}>全部</option>
            <option value="active" ${state.bank.status === "active" ? "selected" : ""}>启用</option>
            <option value="inactive" ${state.bank.status === "inactive" ? "selected" : ""}>停用</option>
          </select>
        </label>
      </div>
      <section class="paper-shell">
        <div class="bank-paper">
          ${data.items.length ? `
            <div class="bank-table-wrap">
              <table class="bank-table">
                <thead>
                  <tr>
                    <th>${kind === "pinyin" ? "多音字" : "组号"}</th>
                    <th>词语</th>
                    <th>${kind === "pinyin" ? "正确读音" : "目标字"}</th>
                    <th>学习周</th>
                    <th>来源</th>
                    <th>状态</th>
                    <th aria-label="操作"></th>
                  </tr>
                </thead>
                <tbody>
                  ${data.items.map((item) => `
                    <tr>
                      <td>${kind === "pinyin"
                        ? `<span class="bank-word">${escapeHtml(item.char)}</span>`
                        : `<span class="module-index">${item.group_no}</span>`}</td>
                      <td>
                        <span class="bank-word">${escapeHtml(item.word)}</span>
                        ${item.note ? `<div class="wrong-count">${escapeHtml(item.note)}</div>` : ""}
                      </td>
                      <td>${kind === "pinyin"
                        ? escapeHtml(item.reading)
                        : `<span class="bank-word">${escapeHtml(item.target)}</span>`}</td>
                      <td>${item.week || "—"}</td>
                      <td>${escapeHtml(item.source)}</td>
                      <td>
                        <span class="status-dot ${item.active ? "" : "off"}">
                          ${item.active ? "启用" : "停用"}
                        </span>
                      </td>
                      <td>
                        <div class="bank-actions">
                          <button class="btn btn-quiet" data-action="bank-edit" data-id="${item.id}">编辑</button>
                          <button class="btn btn-quiet" data-action="bank-toggle" data-id="${item.id}">
                            ${item.active ? "停用" : "启用"}
                          </button>
                          <button class="btn btn-quiet btn-danger" data-action="bank-delete" data-id="${item.id}">删除</button>
                        </div>
                      </td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
            <div class="pagination">
              <span>共 ${data.total} 条，第 ${data.page} / ${data.pages} 页</span>
              <div class="pagination-actions">
                <button class="btn btn-quiet" data-action="bank-page" data-value="${data.page - 1}"
                        ${data.page <= 1 ? "disabled" : ""}>上一页</button>
                <button class="btn btn-quiet" data-action="bank-page" data-value="${data.page + 1}"
                        ${data.page >= data.pages ? "disabled" : ""}>下一页</button>
              </div>
            </div>` : `
            <div class="empty-state">
              <div>
                <div class="empty-state-mark">空</div>
                <h2>没有匹配的词条</h2>
                <p>调整关键词和筛选条件，或新增一条自己的词语。</p>
                <button class="btn btn-primary" data-action="bank-add">新增词条</button>
              </div>
            </div>`}
        </div>
      </section>
    </div>`;
}

function openBankDialog(item = null) {
  const kind = state.bank.kind;
  state.bankDialog = {
    kind,
    item,
    mode: item ? "edit" : "add",
  };
  document.querySelector("#dialog-eyebrow").textContent = item ? "修改词条" : "新增词条";
  document.querySelector("#dialog-title").textContent =
    kind === "pinyin"
      ? (item ? "修改字音词条" : "录入字音词条")
      : (item ? "修改字形词条" : "录入字形词条");
  dialogError.textContent = "";
  dialogFields.innerHTML =
    kind === "pinyin"
      ? `
        <label class="field">
          <span>多音字（只填一个字）</span>
          <input name="char" maxlength="1" required value="${escapeHtml(item?.char || "")}">
        </label>
        <label class="field">
          <span>正确读音</span>
          <input name="reading" required placeholder="例如：pián" value="${escapeHtml(item?.reading || "")}">
        </label>
        <label class="field field-wide">
          <span>词语（必须包含上面的多音字）</span>
          <input name="word" required value="${escapeHtml(item?.word || "")}">
        </label>
        <label class="field">
          <span>学习周</span>
          <input name="week" type="number" min="1" max="99" required value="${item?.week || 1}">
        </label>
        <label class="field field-wide">
          <span>说明（可选）</span>
          <textarea name="note" rows="3">${escapeHtml(item?.note || "")}</textarea>
        </label>`
      : `
        <label class="field">
          <span>目标字</span>
          <input name="target" maxlength="1" required value="${escapeHtml(item?.target || "")}">
        </label>
        <label class="field">
          <span>学习周</span>
          <input name="week" type="number" min="1" max="99" required value="${item?.week || 1}">
        </label>
        <label class="field field-wide">
          <span>正确词语</span>
          <input name="word" required value="${escapeHtml(item?.word || "")}">
        </label>
        <label class="field field-wide">
          <span>同组形近字（用逗号分隔，至少两个字）</span>
          <input name="group_chars" required value="${escapeHtml(item?.group_chars || "")}">
        </label>
        <label class="field field-wide">
          <span>说明（可选）</span>
          <textarea name="note" rows="3">${escapeHtml(item?.note || "")}</textarea>
        </label>`;
  dialog.showModal();
  const firstInput = dialogFields.querySelector("input");
  window.setTimeout(() => firstInput?.focus(), 20);
}

async function saveBankDialog(event) {
  event.preventDefault();
  const values = Object.fromEntries(new FormData(dialogForm).entries());
  const { kind, item, mode } = state.bankDialog;
  if (!values.group_chars && kind === "glyph" && item) {
    values.group_chars = item.group_chars;
  }
  values.kind = kind;
  dialogError.textContent = "";
  const submit = dialogForm.querySelector('[type="submit"]');
  submit.disabled = true;
  try {
    if (mode === "edit") {
      await api(`/api/bank/${kind}/${item.id}`, {
        method: "PUT",
        body: JSON.stringify(values),
      });
      showToast("词条已保存");
    } else {
      await api("/api/bank", {
        method: "POST",
        body: JSON.stringify(values),
      });
      showToast("词条已加入词库");
    }
    dialog.close();
    await loadMeta();
    await loadBank();
    renderBank();
  } catch (error) {
    dialogError.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
}

async function routePage() {
  const hash = location.hash.replace(/^#/, "") || "home";
  if (hash !== "quiz") stopQuizTimer();
  try {
    if (!hash.startsWith("setup/")) {
      await loadMeta();
    }
    if (hash === "home") {
      renderHome();
      return;
    }
    if (hash.startsWith("setup/")) {
      renderSetup(hash.split("/")[1]);
      return;
    }
    if (hash === "quiz") {
      if (!state.session || state.session.status !== "active") {
        loading();
        const payload = await api("/api/session/current");
        state.session = payload.session;
      }
      if (!state.session) {
        go("home");
        return;
      }
      renderQuiz();
      return;
    }
    if (hash === "summary") {
      if (!state.session) {
        go("home");
      } else {
        renderSummary();
      }
      return;
    }
    if (hash === "wrongbook") {
      loading();
      await loadWrongbook();
      renderWrongbook();
      return;
    }
    if (hash === "bank") {
      loading();
      await loadBank();
      renderBank();
      return;
    }
    go("home");
  } catch (error) {
    renderError(error.message);
  }
}

async function resumeSession() {
  try {
    const payload = await api("/api/session/current");
    if (!payload.session) {
      showToast("没有可继续的练习");
      await loadMeta();
      renderHome();
      return;
    }
    state.session = payload.session;
    go("quiz");
  } catch (error) {
    showToast(error.message);
  }
}

async function startSession(force = false) {
  const button = app.querySelector('[data-action="start-session"]');
  if (button) button.disabled = true;
  const countInput = document.querySelector("#setup-count");
  const count = Math.max(1, Math.min(50, Number(countInput?.value || state.setup.count)));
  state.setup.count = count;
  try {
    const payload = await api("/api/session", {
      method: "POST",
      body: JSON.stringify({
        mode: state.setup.mode,
        count,
        words_per_option: state.setup.words,
        weeks: state.setup.weeks,
        delivery: state.setup.delivery,
        force,
      }),
    });
    state.session = payload.session;
    if (payload.session.config.adjustment) {
      showToast(payload.session.config.adjustment);
    }
    go("quiz");
  } catch (error) {
    if (error.status === 409 && error.payload?.code === "active_session") {
      if (window.confirm("已有一份未完成练习。要放弃旧进度并开始新练习吗？")) {
        await startSession(true);
      } else {
        state.session = error.payload.session;
        go("quiz");
      }
      return;
    }
    showToast(error.message);
  } finally {
    if (button) button.disabled = false;
  }
}

async function selectQuizOption(index) {
  if (!state.session || state.session.feedback) return;
  const delivery = state.session.delivery || "practice";
  try {
    const endpoint = delivery === "practice" ? "check" : "select";
    const payload = await api(`/api/session/${state.session.id}/${endpoint}`, {
      method: "POST",
      body: JSON.stringify({
        index: state.session.current_index,
        selected: index,
      }),
    });
    state.session = payload.session;
    renderQuiz();
    if (delivery === "practice") {
      document.querySelector("#feedback-panel")?.scrollIntoView({
        behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
          ? "auto"
          : "smooth",
        block: "nearest",
      });
    }
  } catch (error) {
    showToast(error.message);
  }
}

async function goToQuestion(index) {
  if (!state.session) return;
  const target = Math.max(0, Math.min(Number(index), state.session.total - 1));
  try {
    const payload = await api(`/api/session/${state.session.id}/position`, {
      method: "POST",
      body: JSON.stringify({ index: target }),
    });
    state.session = payload.session;
    renderQuiz();
  } catch (error) {
    showToast(error.message);
  }
}

async function moveQuestion(direction) {
  if (!state.session) return;
  const nextIndex = state.session.current_index + direction;
  if (nextIndex < 0) return;
  if (nextIndex >= state.session.total) {
    await submitExamSession(false);
    return;
  }
  await goToQuestion(nextIndex);
}

function toggleAnswerCard() {
  state.answerCardOpen = !state.answerCardOpen;
  const card = document.querySelector("#exam-answer-card");
  const scrim = document.querySelector(".exam-answer-scrim");
  card?.classList.toggle("is-open", state.answerCardOpen);
  if (scrim) scrim.hidden = !state.answerCardOpen;
}

function saveAndExit() {
  stopQuizTimer();
  go("home");
}

async function submitExamSession(autoSubmit = false) {
  if (!state.session) return;
  const answered = Object.keys(state.session.selections || {}).length;
  const unanswered = state.session.total - answered;
  if (!autoSubmit) {
    const message =
      unanswered > 0
        ? `本卷还有 ${unanswered} 道题未作答，未答题会按错误计入复盘。确定提交吗？`
        : "所有题目均已选择，确定提交并查看结果吗？";
    if (!window.confirm(message)) return;
  }
  try {
    stopQuizTimer();
    const payload = await api(`/api/session/${state.session.id}/submit`, {
      method: "POST",
      body: JSON.stringify({ selections: state.session.selections || {} }),
    });
    state.session = payload.session;
    go("summary");
    if (autoSubmit) showToast("答题时间已到，试卷已自动提交。");
  } catch (error) {
    showToast(error.message);
  }
}

async function cancelSession() {
  if (!state.session) {
    go("home");
    return;
  }
  if (!window.confirm("取消本次练习？未提交的答题进度会丢弃，已经产生的错题仍会保留。")) {
    return;
  }
  try {
    await api(`/api/session/${state.session.id}`, { method: "DELETE" });
    state.session = null;
    state.meta.active_session = null;
    go("home");
  } catch (error) {
    showToast(error.message);
  }
}

async function setWrongTab(tab) {
  state.wrongbook.tab = tab;
  state.wrongbook.search = "";
  renderWrongbook();
}

async function masterWrong(id) {
  try {
    await api(`/api/wrongs/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ mastered: true }),
    });
    await Promise.all([loadMeta(), loadWrongbook()]);
    renderWrongbook();
    showToast("已标记掌握");
  } catch (error) {
    showToast(error.message);
  }
}

async function deleteWrong(id) {
  if (!window.confirm("删除这条错题记录？删除后不能恢复。")) return;
  try {
    await api(`/api/wrongs/${id}`, { method: "DELETE" });
    await Promise.all([loadMeta(), loadWrongbook()]);
    renderWrongbook();
    showToast("错题已删除");
  } catch (error) {
    showToast(error.message);
  }
}

async function toggleBankItem(id) {
  const item = state.bank.data?.items.find((entry) => entry.id === id);
  if (!item) return;
  try {
    await api(`/api/bank/${state.bank.kind}/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ active: !item.active }),
    });
    await Promise.all([loadMeta(), loadBank()]);
    renderBank();
  } catch (error) {
    showToast(error.message);
  }
}

async function deleteBankItem(id) {
  if (!window.confirm("删除这个词条？原始 PDF 词条删除后要通过重新录入才能恢复。")) return;
  try {
    await api(`/api/bank/${state.bank.kind}/${id}`, { method: "DELETE" });
    await Promise.all([loadMeta(), loadBank()]);
    renderBank();
    showToast("词条已删除");
  } catch (error) {
    showToast(error.message);
  }
}

async function openMobileAccess() {
  if (!mobileDialog.open) mobileDialog.showModal();
  const urlNode = document.querySelector("#mobile-access-url");
  const otherNode = document.querySelector("#mobile-access-other");
  urlNode.textContent = "正在获取局域网地址…";
  otherNode.textContent = "";
  try {
    const payload = await api("/api/mobile-access");
    state.mobileAccessUrl = payload.url;
    urlNode.textContent = payload.url || "未检测到可用的局域网地址";
    otherNode.textContent = payload.addresses?.length > 1
      ? `其他可用地址：${payload.addresses.slice(1).join("  ")}`
      : "手机与电脑需要连接同一个 Wi‑Fi。";
  } catch (error) {
    urlNode.textContent = "暂时无法获取局域网地址";
    otherNode.textContent = error.message;
  }
}

async function copyMobileUrl() {
  if (!state.mobileAccessUrl) {
    showToast("还没有可复制的手机地址");
    return;
  }
  try {
    await navigator.clipboard.writeText(state.mobileAccessUrl);
  } catch (_error) {
    const field = document.createElement("textarea");
    field.value = state.mobileAccessUrl;
    field.style.position = "fixed";
    field.style.opacity = "0";
    document.body.appendChild(field);
    field.select();
    document.execCommand("copy");
    field.remove();
  }
  showToast("手机访问地址已复制");
}

document.addEventListener("click", async (event) => {
  const dialogClose = event.target.closest("[data-dialog-close]");
  if (dialogClose) {
    dialogClose.closest("dialog")?.close();
    return;
  }

  const routeTarget = event.target.closest("[data-route]");
  if (routeTarget) {
    event.preventDefault();
    go(routeTarget.dataset.route);
    return;
  }

  const target = event.target.closest("[data-action]");
  if (!target) return;
  const action = target.dataset.action;
  const value = target.dataset.value;

  if (action === "resume") {
    await resumeSession();
  } else if (action === "mobile-access") {
    await openMobileAccess();
  } else if (action === "copy-mobile-url") {
    await copyMobileUrl();
  } else if (action === "setup-delivery") {
    state.setup.delivery = value;
    app.querySelectorAll('[data-action="setup-delivery"]').forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.value === value));
    });
  } else if (action === "setup-words") {
    state.setup.words = Number(value);
    app.querySelectorAll('[data-action="setup-words"]').forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.value === value));
    });
  } else if (action === "setup-week") {
    const week = Number(value);
    state.setup.weeks = state.setup.weeks.includes(week)
      ? state.setup.weeks.filter((item) => item !== week)
      : [...state.setup.weeks, week].sort((a, b) => a - b);
    target.setAttribute("aria-pressed", String(state.setup.weeks.includes(week)));
  } else if (action === "weeks-all") {
    const chips = [...app.querySelectorAll('[data-action="setup-week"]')];
    state.setup.weeks = chips.map((chip) => Number(chip.dataset.value));
    chips.forEach((chip) => chip.setAttribute("aria-pressed", "true"));
  } else if (action === "weeks-none") {
    state.setup.weeks = [];
    app.querySelectorAll('[data-action="setup-week"]').forEach((chip) => {
      chip.setAttribute("aria-pressed", "false");
    });
  } else if (action === "start-session") {
    await startSession();
  } else if (action === "select-option") {
    await selectQuizOption(Number(value));
  } else if (action === "next-question") {
    await moveQuestion(1);
  } else if (action === "previous-question") {
    await moveQuestion(-1);
  } else if (action === "go-question") {
    await goToQuestion(Number(value));
  } else if (action === "toggle-answer-card") {
    toggleAnswerCard();
  } else if (action === "save-exit") {
    saveAndExit();
  } else if (action === "submit-exam") {
    await submitExamSession(false);
  } else if (action === "summary-review") {
    showSummaryReview(value === "wrong");
  } else if (action === "summary-again") {
    const mode = state.session.mode;
    state.session = null;
    go(`setup/${mode}`);
  } else if (action === "wrong-tab") {
    await setWrongTab(value);
  } else if (action === "wrong-start") {
    go(`setup/wrong_${state.wrongbook.tab}`);
  } else if (action === "wrong-master") {
    await masterWrong(Number(target.dataset.id));
  } else if (action === "wrong-delete") {
    await deleteWrong(Number(target.dataset.id));
  } else if (action === "bank-add") {
    openBankDialog();
  } else if (action === "bank-edit") {
    const item = state.bank.data.items.find((entry) => entry.id === Number(target.dataset.id));
    openBankDialog(item);
  } else if (action === "bank-toggle") {
    await toggleBankItem(Number(target.dataset.id));
  } else if (action === "bank-delete") {
    await deleteBankItem(Number(target.dataset.id));
  } else if (action === "bank-page") {
    state.bank.page = Number(value);
    await loadBank();
    renderBank();
  } else if (action === "dialog-close") {
    dialog.close();
  }
});

document.addEventListener("input", (event) => {
  if (event.target.id === "wrong-search") {
    state.wrongbook.search = event.target.value;
    const cursor = event.target.selectionStart;
    renderWrongbook();
    const replacement = document.querySelector("#wrong-search");
    replacement?.focus();
    if (replacement && cursor !== null) replacement.setSelectionRange(cursor, cursor);
  }
});

document.addEventListener("change", async (event) => {
  if (event.target.id === "bank-kind") {
    state.bank.kind = event.target.value;
    state.bank.page = 1;
    await loadBank();
    renderBank();
  } else if (event.target.id === "bank-week") {
    state.bank.week = event.target.value;
    state.bank.page = 1;
    await loadBank();
    renderBank();
  } else if (event.target.id === "bank-status") {
    state.bank.status = event.target.value;
    state.bank.page = 1;
    await loadBank();
    renderBank();
  }
});

let bankSearchTimer = null;
document.addEventListener("input", (event) => {
  if (event.target.id !== "bank-search") return;
  state.bank.q = event.target.value;
  window.clearTimeout(bankSearchTimer);
  bankSearchTimer = window.setTimeout(async () => {
    state.bank.page = 1;
    await loadBank();
    renderBank();
    const search = document.querySelector("#bank-search");
    search?.focus();
  }, 260);
});

dialogForm.addEventListener("submit", saveBankDialog);

document.addEventListener("keydown", (event) => {
  if (location.hash !== "#quiz") return;
  if (["1", "2", "3", "4"].includes(event.key)) {
    if (state.session?.feedback) return;
    event.preventDefault();
    document.querySelector(`[data-action="select-option"][data-value="${Number(event.key) - 1}"]`)?.click();
  } else if (event.key === "ArrowLeft") {
    event.preventDefault();
    moveQuestion(-1);
  } else if (event.key === "ArrowRight") {
    event.preventDefault();
    moveQuestion(1);
  }
});

window.addEventListener("hashchange", routePage);

async function init() {
  loading();
  try {
    await loadMeta();
    if (!location.hash) history.replaceState(null, "", "#home");
    await routePage();
  } catch (error) {
    renderError(error.message);
  }
}

init();
