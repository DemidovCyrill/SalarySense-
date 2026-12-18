import { back, badge, button, callout, canStartCheck, claimLabel, date, empty, escape as e, heading, icon, link, option, options, selectControl } from './ui.js';

const conditionFields = ({ profile, regions, formats }) => `
  <label class="form-field"><span>Регион</span>${selectControl('name="region" data-action="profile-filter"',options(regions,profile.region))}</label>
  <label class="form-field"><span>Формат работы</span>${selectControl('name="format" data-action="profile-filter"',options(formats,profile.format))}</label>`;

const needRole = (title, description) => heading(title,description) + empty('Сначала выбери роль','Каталог и проверки зависят от специальности.',link('Выбрать роль','#/roles','primary'),'layers');
const directionOf = (data, role) => data.directions.find(direction => direction.id === role.direction);
const currentChecks = ({ data, role }) => data.checks.filter(check => check.roleId === role?.id);
const attemptHref = id => `#/checks/attempt/${id}`;
const matchSearch = (query, values) => {
  const normalize = value => value.toLocaleLowerCase('ru-RU').replaceAll('ё','е');
  const terms = normalize(query.trim()).split(/\s+/);
  const text = normalize(values.join(' '));
  return terms.every(term => text.includes(term));
};
const chip = (label, action, value, chosen) => `
  <button type="button" class="chip${chosen ? ' selected' : ''}" data-action="${action}" data-value="${e(value)}" aria-pressed="${chosen}">
    ${e(label)}
  </button>`;
const searchField = (action, value, label) => `
  <label class="search-field">
    <span class="sr-only">${e(label)}</span>${icon('search',18)}
    <input type="search" placeholder="${e(label)}" data-action="${action}" value="${e(value)}" autocomplete="off">
  </label>`;

export function renderRoleList(state) {
  const { data, role, direction = 'all', roleSearch = '' } = state;
  const visible = data.roles.filter(item => (direction === 'all' || item.direction === direction)
    && matchSearch(roleSearch,[
      item.name,item.description,directionOf(data,item)?.name,data.esco?.occupations[item.id]?.title,
    ]));
  if (!visible.length) return `<p class="roles-empty">Роли не найдены. Измени запрос или выбери другое направление.</p>`;
  return `<ul class="roles-list" role="list">${visible.map(item => {
    const category = directionOf(data,item);
    const selected = item.id === role?.id;
    return `<li class="role-card${selected ? ' is-current' : ''}">
      <div class="role-title">
        <p class="role-meta">${e(category?.name)}${selected ? '<span>Текущая роль</span>' : ''}</p>
        <h2>${e(item.name)}</h2>
        <p class="role-description">${e(item.description)}</p>
      </div>
      <dl class="role-coverage">
        <div><dt>Навыки</dt><dd>${item.skillIds.length ? `${e(item.catalog ?? 'Каталог')} · ${item.skillIds.length}` : 'Нет каталога'}</dd></div>
      </dl>
      ${selected ? link('Открыть карту','#/skills','primary') : button('Выбрать роль','choose-role','secondary',item.id)}
    </li>`;
  }).join('')}</ul>`;
}

export function rolesPage(state) {
  const { data, roleSearch = '', direction = 'all' } = state;
  return `<div class="roles-page">
    ${heading('Роль и условия','От выбранной роли зависят карта навыков, доступные проверки и вакансии.')}
    <div class="roles-tools">
      ${searchField('role-search',roleSearch,'Поиск по ролям')}
      <label class="form-field"><span>Направление IT</span>${selectControl('data-role-direction',option('all',direction,'Все направления') + data.directions.map(item => option(item.id,direction,item.name)).join(''))}</label>
    </div>
    <div class="roles-layout">
      <details class="roles-conditions filter-disclosure" data-filter-group="roles"${state.roleFiltersOpen ? ' open' : ''}>
        <summary>Условия поиска</summary>
        <div class="roles-condition-fields">${conditionFields(data)}</div>
      </details>
      <div id="role-list" aria-live="polite">${renderRoleList(state)}</div>
    </div>
  </div>`;
}

const getEvidence = (profile, skillId) => profile.evidence.filter(item => item.skillId === skillId);
const claimOf = (profile,id) => Number.isInteger(profile.claims[id]) ? profile.claims[id] : null;

export function renderSkillList(state) {
  const { data, role, skillView = 'all', skillSearch = '' } = state;
  const profile = data.profile;
  const checks = currentChecks(state);
  const groups = new Map();
  for (const skillId of role?.skillIds ?? []) {
    const skill = data.skills[skillId];
    if (!skill || !matchSearch(skillSearch,[skill.name,...skill.aliases])) continue;
    const claim = claimOf(profile,skill.id);
    const evidence = getEvidence(profile,skill.id);
    if (skillView === 'claimed' && claim === null) continue;
    if (skillView === 'checked' && !evidence.some(item => item.correct > 0)) continue;
    const group = role.skillCounts ? 'Навыки по частоте' : skill.group;
    if (!groups.has(group)) groups.set(group,[]);
    groups.get(group).push({ ...skill, claim, evidence });
  }
  if (!groups.size) return empty('Навыки не найдены',skillSearch ? 'Попробуй другое название или синоним.' : 'Здесь появятся навыки с подходящим статусом.','','search');
  return [...groups].map(([group,items]) => `<section class="skill-group">
    <h2>${e(group)}</h2>
    <ul class="row-list skill-rows">${items.map(skill => {
      const confirmed = skill.evidence.findLast(item => item.correct > 0);
      const fullyConfirmed = skill.evidence.findLast(item => item.total > 0 && item.correct === item.total);
      const latest = skill.evidence.at(-1);
      const reviewedBank = data.profile.attempts.find(item => item.id === (fullyConfirmed ?? latest)?.id)?.checkId;
      const check = checks.find(item => item.id === reviewedBank) ?? checks.find(item => item.skillId === skill.id);
      const retake = data.profile.attempts.some(item => item.checkId === check?.id && item.complete);
      const generated = data.profile.attempts.findLast(item => item.generated && item.skillId === skill.id);
      const rank = skill.claim === null ? '' : String(skill.claim);
      const selected = rank ? 'known' : '';
      const choices = data.claimScale === 'binary'
        ? option('',selected,'Не знаю') + option('known',selected,'Знаю')
        : option('',rank,'Не указано') + data.experience.map((label,index) => option(String(index),rank,label)).join('');
      let testAction = '';
      if (data.claimScale === 'binary' && selected) {
        const label = generated || fullyConfirmed ? 'Пройти снова' : 'Начать тест';
        testAction = generated && !generated.complete
          ? link('Продолжить тест',attemptHref(generated.id),'quiet')
          : `<button type="button" class="button quiet" data-action="generate-check" data-value="${e(skill.id)}">${label}<span class="sr-only"> по навыку ${e(skill.name)}</span></button>`;
      } else if (data.claimScale !== 'binary' && check && canStartCheck(data,check)) {
        testAction = button(retake ? 'Пройти снова' : 'Начать тест','start-check','quiet',check.id);
      }
      return `<li class="list-row skill-row">
        <div class="skill-details">
          <strong>${e(skill.name)}</strong>
          ${fullyConfirmed ? `<div class="skill-confirmed">${badge('Тема подтверждена','mint','check')}</div>` : ''}
          ${role.skillCounts ? `<p>Вакансий с навыком: ${role.skillCounts[skill.id] ?? 0}</p>` : ''}
          ${skill.description ? `<p>${e(skill.description)}</p>` : ''}
          ${confirmed ? `<a class="text-link" href="${attemptHref(confirmed.id)}">Результат проверки: ${e(confirmed.scope)} · ${confirmed.correct} из ${confirmed.total}</a>`
            : latest ? '<p class="skill-evidence">Тема не подтверждена</p>' : ''}
        </div>
        <div class="skill-controls">
          <label class="form-field"><span class="sr-only">${data.claimScale === 'binary' ? 'Знакомство с навыком' : 'Опыт с навыком'} ${e(skill.name)}</span>
            ${selectControl(`data-action="save-claim" data-value="${e(skill.id)}"`,choices)}
          </label>
          ${testAction}
        </div>
      </li>`;
    }).join('')}</ul>
  </section>`).join('');
}

function escoReference(esco, roleId) {
  const occupation = esco?.occupations[roleId];
  if (!occupation) return '';
  const page = (kind, uri) => `https://esco.ec.europa.eu/en/classification/${kind}?uri=${encodeURIComponent(uri)}`;
  return `<details class="source-details esco-reference">
    <summary>Навыки по справочнику ESCO</summary>
    <p>Близкая профессия в ESCO ${e(esco.version)} · <a class="text-link" lang="en" href="${page('occupation',occupation.uri)}">${e(occupation.title)}</a></p>
    <ul class="esco-skills" lang="en">${occupation.skills.map(skill => `<li><a class="text-link" href="${page('skill',skill.uri)}">${e(skill.title)}</a></li>`).join('')}</ul>
    <p class="esco-attribution" lang="en">${e(esco.attribution)}</p>
  </details>`;
}

export function skillsPage(state) {
  const { data, role, skillView = 'all', skillSearch = '' } = state;
  if (!role) return needRole('Карта навыков','Выбери роль и отметь знакомые навыки.');
  const declared = role.skillIds.filter(id => claimOf(data.profile,id) !== null).length;
  const verified = new Set(data.profile.evidence.filter(item =>
    item.total > 0 && item.correct === item.total && role.skillIds.includes(item.skillId)).map(item => item.skillId)).size;
  return `<div class="skills-page">
    ${heading('Карта навыков',`${role.name} · ${data.claimScale === 'binary' ? 'Отметь «Знаю», чтобы начать тест из трёх вопросов.' : 'Укажи свой опыт по каждому навыку.'}`)}
    <div class="skill-summary">
      <p><strong>${declared} из ${role.skillIds.length}</strong> навыков заявлено <span aria-hidden="true">·</span> <strong>${verified}</strong> с проверенной темой</p>
    </div>
    ${escoReference(data.esco, role.id)}
    <div class="skill-toolbar">
          ${searchField('skill-search',skillSearch,'Поиск по навыкам')}
          <div class="chips" role="group" aria-label="Фильтр карты навыков">
            ${chip('Все навыки','skill-view','all',skillView === 'all')}
            ${chip('Заявленные','skill-view','claimed',skillView === 'claimed')}
            ${chip('С проверкой','skill-view','checked',skillView === 'checked')}
          </div>
    </div>
    <div id="skill-list" class="stack" aria-live="polite">${renderSkillList(state)}</div>
  </div>`;
}

const checkBack = href => back(href.startsWith('#/vacancies/') ? 'К вакансии' : 'К карте навыков',href);

function resultPage(attempt, data) {
  const { result } = attempt;
  const areaLabels = { correct:['Верно','mint','check'], incorrect:['Ошибка','amber','x'], unknown:['Не знаю','neutral'] };
  const returnTo = attempt.returnTo?.startsWith('#/vacancies/') ? attempt.returnTo : '#/skills';
  const returnLabel = returnTo === '#/skills' ? 'Вернуться к карте' : 'Вернуться к вакансии';
  const retryAction = data.claimScale === 'binary' ? 'generate-check' : 'start-check';
  const retryId = data.claimScale === 'binary' ? attempt.skillId : attempt.checkId;
  return `${checkBack(returnTo)}${heading('Результат теста',attempt.title)}
    <div class="stack quiz-shell">
      <section class="card pane quiz-card">
        <div class="quiz-result">
          <div><strong>${result.correct} из ${result.total}</strong><p>Верных ответов · ${date(result.date)}</p></div>
        </div>
        <h2>${e(attempt.scope)}</h2>
        <ul class="row-list">${result.areas.map(area => `<li class="list-row"><strong>${e(area.name)}</strong>${badge(...(areaLabels[area.status] ?? ['На проверке','amber']))}</li>`).join('')}</ul>
        ${callout('Что остаётся за рамками',attempt.limit)}
        <div class="actions">${link(returnLabel,returnTo,'primary')}${attempt.roleId === data.profile.roleId && canStartCheck(data,attempt)
          ? `<button type="button" class="button secondary" data-action="${retryAction}" data-value="${e(retryId)}" data-return-to="${e(returnTo)}">Пройти ещё раз</button>`
          : ''}</div>
      </section>
    </div>`;
}

export function attemptPage(state) {
  const { attempt } = state;
  if (!attempt) return empty('Попытка недоступна','Открой тест с карты навыков.',link('К карте навыков','#/skills','secondary'),'shield');
  if (attempt.result) return resultPage(attempt,state.data);
  const { questions, answers } = attempt;
  const unanswered = questions.findIndex((_,index) => !Object.hasOwn(answers,index));
  const index = state.question ?? (unanswered < 0 ? questions.length - 1 : unanswered);
  const question = questions[index];
  if (!question) return empty('Вопрос недоступен','Вернись на карту навыков и попробуй снова.',link('К карте навыков','#/skills','secondary'),'shield');
  const completed = Object.keys(answers).length;
  return `${checkBack(state.returnTo ?? '#/skills')}${heading(attempt.title,attempt.scope)}
    <div class="quiz-shell">
      <section class="card pane quiz-card">
        <header class="section-head"><strong>Вопрос ${index + 1} из ${questions.length}</strong><span class="muted">Ответов: ${completed} из ${questions.length}</span></header>
        <progress class="quiz-progress" aria-label="Сохранено ответов" value="${completed}" max="${questions.length}"></progress>
        <form data-action="quiz-answer" data-index="${index}">
          <fieldset class="quiz-options">
            <legend>${e(question.text)}</legend>
            ${question.options.map((label,optionIndex) => `<label class="quiz-option">
              <input type="radio" name="option" value="${optionIndex}" required${answers[index] === optionIndex ? ' checked' : ''}>
              <span>${e(label)}</span>
            </label>`).join('')}
          </fieldset>
          <div class="actions">
            ${index > 0 ? button('Назад','quiz-question','secondary',String(index - 1)) : ''}
            <button class="button primary" type="submit">${index === questions.length - 1 ? 'Завершить' : 'Дальше'}</button>
          </div>
        </form>
        <p class="muted note">Ответы сохраняются после перехода к следующему вопросу.</p>
      </section>
    </div>`;
}

export function profilePage({ data,role }) {
  const { profile } = data;
  const demo = data.snapshot.mode === 'demo';
  return `${heading('Профиль и данные',role?.name ?? 'Роль не выбрана')}
    <div class="profile-settings">
      <section class="settings-section">
        <div><h2>Условия поиска</h2><p>Влияют на вакансии и зарплаты в обзоре рынка.</p></div>
        <div>
          <div class="filters">${conditionFields(data)}</div>
          ${link(role ? 'Сменить роль' : 'Выбрать роль','#/roles','quiet')}
        </div>
      </section>
      <section class="settings-section">
        <div><h2>Сохранённые данные</h2>${demo ? '<p>Данные демо-профиля хранятся до перезапуска локального сервера.</p>' : ''}</div>
        <dl class="settings-data">
          <div><dt>Отметки опыта <small>По всем ролям</small></dt><dd>${Object.keys(profile.claims).length}</dd></div>
          <div><dt>Попытки проверок <small>По выбранной роли</small></dt><dd>${profile.attempts.length}</dd></div>
        </dl>
      </section>
      <section class="settings-section">
        <div><h2>Удаление профиля</h2><p>Удалит отметки опыта, ответы и результаты. ${demo ? 'Откроется новый пустой профиль.' : 'Сессия завершится.'}</p></div>
        <div>${button('Удалить профиль','confirm-delete','danger')}</div>
      </section>
    </div>`;
}
