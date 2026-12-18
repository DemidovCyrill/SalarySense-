import { escape as e, icon, money, option, options, safeUrl, salaryText } from './ui.js';

const action = (label, name, value = '', style = 'secondary') =>
  `<button class="button ${style}" type="button" data-action="${name}" data-value="${e(value)}">${e(label)}</button>`;

export const profileLink = '<a class="button secondary" href="#/profile">Открыть профиль</a>';

const prompts = [
  ['Найти вакансии', 'Подбери вакансии под мой профиль'],
  ['Проверить навык', '', 'pick-test'],
  ['Узнать зарплаты', 'Какие зарплаты предлагают по моей роли?'],
];

export function chatThread({ messages, pending, data }) {
  if (!messages.length) return '<section class="welcome"><h1>Какую работу вы ищете?</h1></section>';
  return `<h1 class="sr-only">Чат</h1><div class="thread" role="log" aria-label="Диалог">${messages.map(message => messageView(message, data, pending)).join('')}</div>`;
}

export function chatPage(state) {
  return `<div class="chat">
    <div class="chat-stream" tabindex="0" role="region" aria-label="История сообщений">${chatThread(state)}</div>
    <div class="composer-wrap"><form class="composer" id="chat-form" aria-label="Сообщение в чат">
      <label class="sr-only" for="chat-message">Ваш вопрос</label>
      <textarea id="chat-message" name="message" rows="2" maxlength="1600" placeholder="Например, найди вакансии аналитика на удалёнке" required>${e(state.draft)}</textarea>
      <button type="submit" class="send" aria-label="Отправить сообщение">Отправить</button>
    </form>
    <div class="prompts">${prompts.map(([label, prompt, command = 'prompt']) =>
      `<button type="button" class="prompt" data-action="${command}" data-value="${e(prompt)}">${label}</button>`
    ).join('')}</div></div>
  </div>`;
}

function loading(kind, text, id = '') {
  return `<div class="thinking loading-${kind}" role="status"${id ? ` id="message-${e(id)}"` : ''}>
    <span class="loading-label">${e(text)}</span>
    <div class="skeleton" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
  </div>`;
}

function messageView(message, data, pending) {
  if (message.pickTest) {
    const ids = Object.keys(data.profile.claims).filter(id => data.skills[id]);
    return `<section class="quiz" id="message-${message.id}" tabindex="-1"><h2>Какой навык проверим?</h2>
      ${ids.length && data.profile.roleId ? `<div class="test-skills">${ids.map(id => action(data.skills[id].name,'test',id)).join('')}</div>`
        : `<p>Выберите роль и отметьте знакомые навыки в профиле.</p>${profileLink}`}</section>`;
  }
  if (message.waiting === 'queued') return '<p class="thinking">Ждём предыдущий ответ…</p>';
  if (message.waiting) {
    if (message.skillId || /(?:тест|квиз)(?![а-яё])|проверь меня/iu.test(message.query)) {
      return loading('test','Готовим и проверяем три вопроса…',message.id);
    }
    if (message.searching || /ваканси|подбери|ищу работу/iu.test(message.query)) {
      return loading('jobs','Подбираем вакансии…',message.id);
    }
    return loading('reply','Готовим ответ…',message.id);
  }
  if (message.user) return `<article class="message user"><h2 class="sr-only">Вы</h2><p>${e(message.user)}</p></article>`;
  if (message.error) return `<article class="message error-message" id="message-${message.id}" tabindex="-1">
    <h2>Запрос не выполнен</h2><p>${e(message.error)}</p>
    ${action('Повторить', 'retry-chat', message.id)}
  </article>`;
  return `<article class="message assistant" id="message-${message.id}" tabindex="-1">
    <h2 class="sr-only">Ассистент</h2>
    ${message.answer ? `<p class="message-text">${e(message.answer)}</p>` : ''}
    ${message.vacancies?.length ? `<div class="vacancy-list">${message.vacancies.map(vacancy).join('')}</div>` : ''}
    ${message.attempt ? quiz(message, data, pending) : message.skillId ? data.profile.roleId && Object.hasOwn(data.profile.claims,message.skillId) ? action('Начать тест','test',message.skillId,'primary') : profileLink : ''}
    ${message.sources?.length ? `<details class="sources"><summary>Источники (${message.sources.length})</summary><ul>${message.sources.map(source => {
      const url = safeUrl(source.url);
      const label = e([source.id, source.title, source.id?.startsWith('AV-') ? source.section : ''].filter(Boolean).join(' · '));
      return `<li>${url ? `<a href="${e(url)}" target="_blank" rel="noopener noreferrer">${label}</a>` : label}
        ${source.fragment ? `<p>${e(source.fragment)}</p>` : ''}</li>`;
    }).join('')}</ul></details>` : ''}
  </article>`;
}

function vacancy(job) {
  const url = safeUrl(job.url);
  const confirmed = job.confirmed ?? [];
  const known = (job.skills ?? []).filter(skill => !confirmed.includes(skill));
  const missing = job.missing ?? [];
  const group = (title, items, className = '') => items.length
    ? `<div><dt>${title} (${items.length})</dt><dd class="${className}">${e(items.join(', '))}</dd></div>` : '';
  const pay = typeof job.salary === 'string' ? job.salary : salaryText(job.salary);
  const {minMonths, maxMonths} = job.experience ?? {};
  const experience = minMonths === 0 && maxMonths == null ? 'без опыта' : minMonths == null ? ''
    : maxMonths != null && maxMonths !== minMonths ? `${minMonths}–${maxMonths} мес.`
    : maxMonths === minMonths ? `${minMonths} мес.` : `от ${minMonths} мес.`;
  const level = job.levelBasis === 'experience' ? `${job.level} по стажу` : job.level;
  const terms = [job.regions?.join(', ') || job.region, job.format, level, experience].filter(Boolean);
  const matched = known.length + confirmed.length;
  const total = matched + missing.length;
  return `<section class="vacancy">
    <div class="vacancy-head">
      <div>
        <p class="employer">${e(job.company)}</p>
        <h3>${e(job.title)}</h3>
      </div>
      ${job.matchPercent == null ? '' : `<div class="match">
        <strong>${e(job.matchPercent)}%</strong> совпадения
      </div>`}
    </div>
    <p class="terms">${terms.map(e).join(' · ')}</p>
    <p class="pay">${e(pay)}${job.salary?.tax ? ` <small>· ${e(job.salary.tax)}</small>` : ''}</p>
    <div class="vacancy-foot">
      ${total ? `<details class="vacancy-skill-details">
        <summary>Навыки · совпало ${matched} из ${total}</summary>
        <dl class="vacancy-skills">${group('Знакомые',known)}${group('Подтверждённые темы',confirmed,'verified')}${group('Не указаны в профиле',missing)}</dl>
      </details>` : ''}
      ${job.mode === 'demo' || job.status === 'stale' ? `<span class="pill">${job.mode === 'demo' ? 'Демовакансия' : 'Устарела'}</span>` : ''}
      ${url ? `<a href="${e(url)}" target="_blank" rel="noopener noreferrer">Открыть объявление</a>` : ''}
    </div>
  </section>`;
}

function quiz(message, data, pending) {
  const { attempt, id } = message;
  if (attempt.result) {
    const { result } = attempt;
    const confirmed = result.total > 0 && result.correct === result.total;
    const labels = { correct:'Верно', incorrect:'Ошибка', unknown:'Не знаю' };
    return `<section class="quiz">
      <div class="quiz-meta"><h3>Результат теста</h3><span class="pill">${result.correct} из ${result.total} верно</span></div>
      <p>${e(attempt.scope ?? attempt.title)}</p>
      <p class="result-label">${confirmed ? 'Тема подтверждена' : 'Тема пока не подтверждена'}</p>
      <ul class="result-list">${result.areas.map(area => `<li><span>${e(area.name)}</span><strong>${e(labels[area.status] ?? area.status)}</strong></li>`).join('')}</ul>
      <p class="muted">${e(attempt.limit || 'Проверка относится к конкретной теме навыка.')}</p>
      ${attempt.roleId === data.profile.roleId ? action('Пройти ещё раз','retry-test',id,'primary') : ''}
    </section>`;
  }
  const { questions, answers } = attempt;
  const index = questions.findIndex((_, position) => !Object.hasOwn(answers, position));
  const question = questions[index];
  return `<section class="quiz"><div class="quiz-meta"><h3>${e(attempt.title)}</h3>
    <span>${question ? `Вопрос ${index + 1} из ${questions.length}` : 'Все ответы сохранены'}</span></div>
    <progress aria-label="Сохранено ответов" max="${questions.length}" value="${Object.keys(answers).length}"></progress>
    ${message.quizError ? `<p class="inline-error" role="alert">${e(message.quizError)}</p>` : ''}
    <form class="quiz-form" data-message="${id}" data-index="${index}">
      ${question ? `<fieldset${pending ? ' disabled' : ''}><legend>${e(question.text)}</legend>${question.options.map((label, position) =>
        `<label class="quiz-option"><input type="radio" name="option" value="${position}" required${position === message.selected ? ' checked' : ''}><span>${e(label)}</span></label>`
      ).join('')}</fieldset>` : ''}
      <button class="button primary" type="submit"${pending ? ' disabled' : ''}>${index >= 0 && index < questions.length - 1 ? 'Дальше' : 'Завершить тест'}</button>
    </form>
  </section>`;
}

export function statisticsPage({ data, statistics, statisticsError }) {
  const role = data.roles.find(role => role.id === data.profile.roleId);
  return `<div class="inner-page statistics">
    <header class="page-heading"><div><h1>Статистика</h1>
      ${role ? `<p>${[role.name,data.profile.region,data.profile.format].map(e).join(' · ')}</p>` : ''}
    </div>${role ? profileLink : ''}</header>
    ${!role ? `<section class="panel empty"><h2>Выберите роль</h2><p>Статистика появится после выбора роли в профиле.</p>${profileLink}</section>` :
      `
      ${data.snapshot?.mode === 'demo' ? '<p class="callout">Статистика по демоданным</p>' : ''}
      ${statisticsError ? `<p class="inline-error" role="alert">${e(statisticsError)}</p>${action('Повторить','reload-stats')}` :
        statistics ? statPanels(statistics) : loading('stats','Загружаем статистику…')}`}
  </div>`;
}

function statPanels(statistics) {
  if (!statistics.total) return '<section class="panel empty"><h2>Вакансий не найдено</h2><p>По выбранным условиям нет данных для статистики.</p></section>';
  const ungraded = statistics.total - statistics.levels.reduce((sum, row) => sum + row.count, 0);
  return `<section class="panel levels">
    <div class="stat-context"><div><h2>Вакансии по уровням</h2><p>Совпадение учитывает навыки и указанный стаж.</p></div><span class="sample">Всего вакансий <strong>${statistics.total}</strong></span></div>
    <div class="table-wrap" role="region" aria-label="Вакансии, совпадение и зарплаты по уровням" tabindex="0"><table><thead><tr><th scope="col">Уровень</th><th scope="col">Вакансий</th><th scope="col">Среднее совпадение</th><th scope="col">Зарплаты</th></tr></thead>
      <tbody>${statistics.levels.map(row => `<tr><th scope="row">${e(row.level)}</th><td>${row.count}${row.inferred ? `<small>По стажу: ${row.inferred}</small>` : ''}</td>
        <td>${row.averageMatch == null ? '—' : `<div class="match-cell"><strong>${e(row.averageMatch)}%</strong><progress aria-label="Совпадение ${e(row.level)}" value="${e(row.averageMatch)}" max="100"></progress></div><small>В расчёте: ${row.scored}</small>`}</td>
        <td>${gradeSalary(row)}</td></tr>`).join('')}</tbody></table></div>
    <div class="mobile-levels">${statistics.levels.map(row => `<section><h3>${e(row.level)}</h3><dl>
      <div><dt>Вакансий</dt><dd>${row.count}${row.inferred ? ` · по стажу: ${row.inferred}` : ''}</dd></div>
      <div><dt>Среднее совпадение</dt><dd>${row.averageMatch == null ? '—' : `${row.averageMatch}% · ${row.scored} в расчёте`}</dd></div>
      <div><dt>Зарплата</dt><dd>${gradeSalary(row)}</dd></div>
    </dl></section>`).join('')}</div>
    <p class="muted note">${ungraded > 0 ? `Без определённого уровня: ${ungraded}. ` : ''}Медиана считается по полным вилкам. «От» и «до» показывают опубликованную границу.</p>
  </section>
  <div class="market-tables">
  ${publishedSalaries(statistics.salaryOffers ?? [])}
  <section class="panel"><h2>Навыки в объявлениях</h2>
    ${statistics.skills.length ? skillFrequency(statistics.skills.slice(0,6)) + (statistics.skills.length > 6 ?
      `<details class="more-skills"><summary>Остальные навыки (${statistics.skills.length - 6})</summary>${skillFrequency(statistics.skills.slice(6))}</details>` : '') :
      '<p class="muted">В выборке нет данных о навыках.</p>'}
  </section></div>`;
}

function gradeSalary({salary,salaryOffers = []}) {
  if (salary) return `<strong>${money(salary.median)}</strong><small>${money(salary.min)}–${money(salary.max)} · вилок: ${salary.count}</small>`;
  if (!salaryOffers.length) return 'Нет данных';
  const amounts = [...new Set(salaryOffers.map(salaryText))];
  return `<strong>${amounts.slice(0,2).map(e).join(' · ')}</strong><small>Объявлений с суммой: ${salaryOffers.length}</small>`;
}

function publishedSalaries(offers) {
  if (!offers.length) return '';
  const list = rows => `<table class="offers" aria-label="Зарплаты по вакансиям">
    <thead><tr><th scope="col">Вакансия</th><th scope="col">Зарплата</th></tr></thead>
    <tbody>${rows.map(offer => {
      const url = safeUrl(offer.url);
      const title = e(offer.title);
      return `<tr><th scope="row">${url ? `<a href="${e(url)}" target="_blank" rel="noopener noreferrer">${title}</a>` : title}</th><td>${e(salaryText(offer))}</td></tr>`;
    }).join('')}</tbody></table>`;
  return `<section class="panel"><h2>Опубликованные предложения</h2>
    ${list(offers.slice(0,5))}${offers.length > 5 ? `<details><summary>Остальные предложения (${offers.length - 5})</summary>${list(offers.slice(5))}</details>` : ''}</section>`;
}

function skillFrequency(rows) {
  return `<table class="frequency" aria-label="Частота навыков">
    <thead><tr><th scope="col">Навык</th><th scope="col">Вакансий</th><th scope="col">Доля</th></tr></thead>
    <tbody>${rows.map(skill => `<tr><th scope="row">${e(skill.name)}</th><td>${skill.count}</td>
      <td>${e(skill.percent)}%<progress aria-label="${e(skill.name)}, доля объявлений" value="${e(skill.percent)}" max="100"></progress></td>
    </tr>`).join('')}</tbody></table>`;
}

export function profilePage({ data }) {
  const { profile, roles, regions, formats, directions } = data;
  const role = roles.find(role => role.id === profile.roleId);
  const resume = profile.resume;
  const months = profile.experienceMonths ?? resume?.experienceMonths ?? '';
  return `<div class="inner-page profile">
    <header class="page-heading"><h1>Профиль</h1></header>
    <div class="profile-top">
    <section class="panel"><h2>Роль и опыт</h2><p class="muted">Опыт и навыки из профиля считаются заявленными.</p>
      <form id="profile-form" class="form-stack">
        <div class="form-grid"><label>Роль<select name="roleId">${option('',profile.roleId ?? '', 'Выберите роль')}${directions.map(direction => {
          const group = roles.filter(item => item.direction === direction.id);
          return group.length ? `<optgroup label="${e(direction.name)}">${group.map(item => option(item.id,profile.roleId,item.name)).join('')}</optgroup>` : '';
        }).join('')}</select></label>
        <label>Опыт, месяцев<input name="experienceMonths" type="number" min="0" max="1200" step="1" value="${e(months)}"></label>
        <label>Регион<select name="region">${options(regions,profile.region)}</select></label><label>Формат работы<select name="format">${options(formats,profile.format)}</select></label></div>
        ${role ? `<p class="role-readiness">${e(role.catalog ?? 'Каталог')}: ${role.skillIds.length} навыков · ${role.criteria ? 'Есть ориентиры' : 'Критерии готовятся'} · ${role.skillIds.some(id => data.quizDraftSkills?.includes(id) || data.checks.some(check => check.roleId === role.id && check.skillId === id)) ? 'Есть темы для проверки' : 'Проверки готовятся'}</p>` : ''}
        <button class="button primary" type="submit">Сохранить профиль</button>
      </form>
    </section>
    <section class="panel resume"><h2>Резюме</h2><p class="muted">Загрузите резюме, чтобы заполнить опыт и навыки.</p>
      ${resume ? `<div class="resume-summary"><div><strong>${e(resume.filename)}</strong><p>Найдено навыков: ${Object.keys(resume.skills).length}</p></div>${action('Удалить резюме','delete-resume')}</div>` : ''}
      <form id="upload-form" class="upload-form"><label class="file-area">
        <input aria-label="Файл резюме" name="file" type="file" accept=".pdf,.docx,.txt" required>
        <span class="filename">Выберите файл</span><span>PDF, DOCX или TXT до 5 МБ</span>
      </label><button class="button secondary" type="submit">Загрузить</button></form>
      <details class="paste"><summary>Вставить текст резюме</summary><form id="paste-form" class="form-stack"><label>Текст резюме<textarea name="resumeText" rows="4" placeholder="Вставьте текст резюме" required></textarea></label><button class="button secondary" type="submit">Сохранить текст</button></form></details>
    </section>
    </div>
    ${skillPanel(data, role)}
    <section class="account"><h2>Данные профиля</h2><p class="muted">Удаление очистит резюме, навыки, опыт и результаты тестов в этой сессии.</p>
      ${action('Удалить профиль','confirm-delete','','danger')}
    </section>
  </div>`;
}

function skillPanel(data, role) {
  const { profile } = data;
  const custom = profile.customSkills ?? {};
  const imported = profile.resume?.skills ?? {};
  const skillName = id => data.skills[id]?.name ?? custom[id] ?? imported[id] ?? id;
  const ownIds = [...new Set([...Object.keys(profile.claims), ...profile.evidence.map(item => item.skillId)])];
  const suggested = (role?.skillIds ?? []).filter(id => !ownIds.includes(id));
  const pendingIds = new Set(profile.attempts.filter(attempt => !attempt.complete).map(attempt => attempt.skillId));
  const skillRows = ids => `<ul class="skill-list">${ids.map(id => {
    const name = skillName(id);
    const declared = Object.hasOwn(profile.claims,id);
    const evidence = profile.evidence.find(item => item.skillId === id && item.total > 0 && item.correct === item.total);
    const canTest = role && declared && data.skills[id];
    const removeAction = Object.hasOwn(custom,id) || Object.hasOwn(imported,id) ? 'remove-skill' : 'unclaim';
    return `<li><div><strong>${e(name)}</strong>
      <span class="skill-status${evidence ? ' verified' : ''}">${evidence ? `${icon('check',15)} Тема подтверждена` : declared ? Object.hasOwn(imported,id) ? 'Из резюме' : 'Заявлено' : 'Не указано'}</span></div>
      <div class="skill-actions">${!declared && data.skills[id] ? action('Знаю','claim',id) : ''}
      ${canTest ? action(pendingIds.has(id) ? 'Продолжить тест' : 'Начать тест','test',id) : ''}
      ${declared ? action('Убрать',removeAction,id,'quiet') : ''}</div></li>`;
  }).join('')}</ul>`;
  return `<section class="panel skills"><div class="panel-title"><div><h2>Навыки</h2><p>Тест подтверждает только проверенную тему.</p></div></div>
    <form id="skill-form" class="upload-form"><label><input aria-label="Добавить навык вручную" name="skill" maxlength="80" placeholder="Добавить навык, например SQL" required></label><button class="button secondary" type="submit">Добавить</button></form>
    ${ownIds.length ? skillRows(ownIds) : '<p class="muted">Добавьте знакомые навыки или загрузите резюме.</p>'}
    ${suggested.length ? `<details class="more-skills"><summary>Навыки по выбранной роли (${suggested.length})</summary>${skillRows(suggested)}</details>` : ''}
  </section>`;
}
