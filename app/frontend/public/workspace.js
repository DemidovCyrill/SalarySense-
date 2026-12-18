import { api } from './api.js';
import { chatPage, chatThread, profilePage, statisticsPage } from './screens.js';
import { escape as e } from './ui.js';

const root = document.querySelector('#app');
const notice = document.querySelector('#notice');
const storage = 'salarysense-chat-v1';
const navigation = [['chat','Чат'],['statistics','Статистика'],['profile','Профиль']];
const state = { data:null, messages:[], draft:'', pending:false, statistics:null, statisticsError:'' };
const outbox = [];
let noticeTimer;
let statsRequest = 0;

try {
  state.messages = JSON.parse(sessionStorage.getItem(storage) ?? '[]').map(item => item.waiting
    ? item.skillId ? {id:item.id,skillId:item.skillId,answer:'Генерация прервалась. Можно продолжить тест.'}
      : {id:item.id, query:item.query, error:'Ответ прервался при перезагрузке страницы.'} : item);
} catch { state.messages = []; }

function saveMessages() {
  try { sessionStorage.setItem(storage, JSON.stringify(state.messages.slice(-60))); } catch { /* storage may be disabled */ }
}

function pageName() {
  const hash = location.hash;
  if (/^#\/(?:statistics|market)$/.test(hash)) return 'statistics';
  if (/^#\/(?:profile|roles|skills)$/.test(hash)) return 'profile';
  return 'chat';
}

function render(focus = '', scroll = false) {
  if (!state.data) return;
  const page = pageName();
  const stream = root.querySelector('.chat-stream');
  if (page === 'chat' && stream) {
    const composer = root.querySelector('#chat-message');
    const nearEnd = stream.scrollHeight - stream.scrollTop - stream.clientHeight < 110;
    stream.innerHTML = chatThread(state);
    if (composer.value !== state.draft) composer.value = state.draft;
    if (scroll || nearEnd) stream.scrollTop = stream.scrollHeight;
    const target = focus && document.getElementById(focus);
    if (target) {
      target.classList.add('arrived');
      if (nearEnd && target.querySelector('.vacancy-list') && target.matches('.thread > :last-child')) {
        stream.scrollTop = Math.max(0, stream.scrollTop + target.getBoundingClientRect().top - stream.getBoundingClientRect().top - 24);
      }
      if (document.activeElement !== composer) target.focus({preventScroll:true});
      const quiz = target.querySelector('.quiz');
      if (quiz && (nearEnd || target === stream.querySelector('.thread > :last-child'))) {
        quiz.scrollIntoView({block:quiz.offsetHeight > stream.clientHeight ? 'start' : 'nearest'});
      }
    }
    return;
  }
  const views = { chat:chatPage, profile:profilePage, statistics:statisticsPage };
  const role = state.data.roles.find(item => item.id === state.data.profile.roleId);
  root.classList.toggle('chat-shell',page === 'chat');
  root.innerHTML = `<header class="top">
    <div class="top-inner"><a class="brand" href="#/chat" aria-label="SalarySense, чат">Salary<span>Sense</span></a>
    <nav aria-label="Основное меню">${navigation.map(([id,label]) => `<a href="#/${id}"${page === id ? ' aria-current="page"' : ''}><span>${label}</span></a>`).join('')}</nav>
    <a class="role-link" href="#/profile">${e(role?.name ?? 'Выбрать роль')}</a></div>
  </header><main id="main" class="${page === 'chat' ? 'chat-main' : ''}" tabindex="-1">${views[page](state)}</main>`;
  if (page === 'chat') {
    const currentStream = root.querySelector('.chat-stream');
    currentStream.scrollTop = currentStream.scrollHeight;
  }
  if (focus) document.getElementById(focus)?.focus();
}

function announce(message, error = false, loading = false) {
  notice.classList.toggle('loading-label',loading);
  notice.textContent = message;
  notice.classList.toggle('notice-error',error);
  notice.classList.add('visible');
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => notice.classList.remove('visible'), 6500);
}

function setProfile(profile) {
  state.data.profile = profile;
  state.statistics = null;
  state.statisticsError = '';
}

async function loadStats() {
  const request = ++statsRequest;
  state.statisticsError = '';
  try {
    const data = await api.statistics();
    if (request === statsRequest) state.statistics = data;
  } catch (error) {
    if (request === statsRequest) state.statisticsError = error.message;
  }
  if (pageName() === 'statistics') render();
}

function afterRoute() {
  notice.classList.remove('visible');
  if (!state.data || location.hash === '#main') return;
  render();
  if (pageName() === 'statistics' && !state.statistics) void loadStats();
}

function pushMessage(payload) {
  const message = {id:crypto.randomUUID(), ...payload};
  state.messages.push(message);
  saveMessages();
  return message;
}

function showTestPicker() {
  const message = pushMessage({pickTest:true});
  render('',true);
  document.querySelector('#message-' + message.id + ' :is(button,a)')?.focus();
}

function chat(message, retryId = '') {
  const text = message.trim();
  if (!text) return;
  if (!retryId) {
    pushMessage({user:text});
    state.draft = '';
    if (/^(?:хочу |давай |дай |составь |пройти )?(?:тест|квиз|проверить навык)[.!?]?$/i.test(text)) {
      showTestPicker();
      return;
    }
  }
  const waiting = {query:text, waiting:outbox.length ? 'queued' : 'active'};
  const response = retryId ? {...waiting,id:retryId} : pushMessage(waiting);
  if (retryId) state.messages = state.messages.map(item => item.id === retryId ? response : item);
  outbox.push(response);
  saveMessages();
  render('',true);
  if (outbox.length === 1) void sendMessages();
}

async function sendMessages() {
  while (outbox.length) {
    const response = outbox[0];
    const index = state.messages.indexOf(response);
    const recent = state.messages.slice(0,Math.max(0,index - 1)).flatMap(item => {
      if (item.user) return [{role:'user',text:item.user.slice(0,600)}];
      if (item.answer) return [{role:'assistant',text:item.answer.slice(0,600)}];
      return [];
    }).slice(-6);
    if (response.waiting === 'queued') {
      response.waiting = 'active';
      if (pageName() === 'chat') render();
    }
    const started = performance.now();
    try {
      const result = await api.assistant(response.query,recent);
      const remaining = 1000 - (performance.now() - started);
      if (Array.isArray(result.vacancies) && remaining > 0 && pageName() === 'chat' && !document.hidden) {
        if (!document.getElementById('message-' + response.id)?.matches('.loading-jobs')) {
          response.searching = true;
          render();
        }
        await new Promise(resolve => setTimeout(resolve,remaining));
        delete response.searching;
      }
      Object.assign(response,result);
      if (response.attempt) keepLatestQuiz(response);
    }
    catch (error) { response.error = error.message; }
    delete response.waiting;
    outbox.shift();
    saveMessages();
    if (pageName() === 'chat') render('message-' + response.id);
  }
}

function keepLatestQuiz(response) {
  state.messages = state.messages.filter(item => item === response || item.attempt?.id !== response.attempt.id);
}

async function startTest(skillId) {
  if (!skillId || state.pending) return;
  if (pageName() !== 'chat') location.hash = '#/chat';
  state.pending = true;
  const response = pushMessage({skillId,waiting:'active'});
  render('',true);
  try {
    const attempt = await api.generateAttempt(skillId,'#/chat');
    Object.assign(response,{attempt,sources:attempt.sources,answerMode:'rag'});
    keepLatestQuiz(response);
  } catch (error) { Object.assign(response,{answer:error.message,answerMode:'data'}); }
  finally {
    delete response.waiting;
    state.pending = false;
    saveMessages();
  }
  if (pageName() === 'chat') render('message-' + response.id);
}

async function submitQuiz(form) {
  if (state.pending) return;
  const message = state.messages.find(item => item.id === form.dataset.message);
  if (!message?.attempt) return;
  const index = Number(form.dataset.index);
  const option = new FormData(form).get('option');
  if (index >= 0 && option === null) return;
  state.pending = true;
  message.quizError = '';
  message.selected = option === null ? null : Number(option);
  render();
  try {
    if (index >= 0) message.attempt = await api.answer(message.attempt.id,index,Number(option));
    if (Object.keys(message.attempt.answers).length === message.attempt.questions.length) {
      const completed = await api.finish(message.attempt.id);
      message.attempt = completed.attempt ?? {...message.attempt,result:completed.result};
      setProfile(completed.profile);
    }
    message.selected = null;
  } catch (error) { message.quizError = error.message; }
  finally {
    state.pending = false;
    saveMessages();
    if (pageName() === 'chat') {
      render('message-' + message.id);
      document.querySelector(`#message-${message.id} input`)?.focus();
    }
  }
}

async function changeProfile(action, success) {
  if (state.pending) return;
  state.pending = true;
  document.querySelectorAll('main button').forEach(button => { button.disabled = true; });
  try {
    setProfile(await action());
    announce(success);
  } catch (error) { announce(error.message,true); }
  finally { state.pending = false; render(); }
}

root.addEventListener('input', event => {
  if (event.target.id === 'chat-message') state.draft = event.target.value;
});
root.addEventListener('change', event => {
  const input = event.target;
  if (input.matches('#upload-form input[type=file]')) {
    input.form.querySelector('.filename').textContent = input.files[0]?.name || 'Выберите файл';
  }
});
root.addEventListener('keydown', event => {
  if (event.target.id === 'chat-message' && event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    event.target.form.requestSubmit();
  }
});
root.addEventListener('submit', event => {
  const form = event.target;
  event.preventDefault();
  const data = new FormData(form);
  if (form.id === 'chat-form') void chat(String(data.get('message')));
  if (form.classList.contains('quiz-form')) void submitQuiz(form);
  if (form.id === 'profile-form') {
    const experienceMonths = data.get('experienceMonths');
    const input = {
      roleId:data.get('roleId') || null, region:data.get('region'), format:data.get('format'),
      experienceMonths:experienceMonths === '' ? null : Number(experienceMonths),
    };
    void changeProfile(() => api.saveProfile(input),'Профиль сохранён');
  }
  if (form.id === 'upload-form') {
    const file = data.get('file');
    if (file?.size) {
      if (file.size > 5 * 1024 * 1024) { announce('Выберите файл до 5 МБ.',true); return; }
      announce('Разбираем резюме на этом компьютере…',false,true);
      void changeProfile(() => api.uploadResume(file.name,file),'Резюме обработано. Данные в профиле.');
    }
  }
  if (form.id === 'paste-form') {
    const text = String(data.get('resumeText')).trim();
    if (text) {
      announce('Разбираем резюме на этом компьютере…',false,true);
      void changeProfile(() => api.uploadResume('resume.txt',new Blob([text])),'Данные добавлены в профиль');
    }
  }
  if (form.id === 'skill-form') void changeProfile(() => api.saveProfile({addSkill:data.get('skill')}),'Навык добавлен');
});

root.addEventListener('click', event => {
  const button = event.target.closest('button[data-action]');
  if (!button || state.pending) return;
  const {action,value} = button.dataset;
  const message = state.messages.find(item => item.id === value);
  if (action === 'pick-test') showTestPicker();
  if (action === 'prompt') {
    const composer = root.querySelector('#chat-message');
    state.draft = value;
    composer.value = value;
    composer.focus();
    composer.setSelectionRange(value.length, value.length);
  }
  if (action === 'retry-chat' && message) void chat(message.query,value);
  if (action === 'test' || action === 'retry-test') void startTest(message?.attempt?.skillId ?? value);
  if (action === 'reload-stats') void loadStats();
  if (action === 'claim' || action === 'unclaim') void changeProfile(
    () => api.saveProfile({claim:{id:value,known:action === 'claim'}}),'Навыки обновлены',
  );
  if (action === 'remove-skill') void changeProfile(() => api.saveProfile({removeSkill:value}),'Навык удалён');
  if (action === 'delete-resume' && window.confirm('Удалить данные, добавленные из резюме?')) {
    void changeProfile(() => api.deleteResume(),'Резюме удалено');
  }
  if (action === 'confirm-delete' && window.confirm('Удалить данные профиля и историю чата?')) {
    void changeProfile(async () => {
      const profile = await api.deleteProfile();
      state.messages = [];
      saveMessages();
      return profile;
    },'Профиль удалён');
  }
});

document.querySelector('.skip')?.addEventListener('click', event => {
  event.preventDefault();
  document.querySelector('#main')?.focus();
});
window.addEventListener('hashchange',afterRoute);
function sizeViewport() {
  const height = window.visualViewport?.height ?? window.innerHeight;
  document.documentElement.style.setProperty('--viewport-height',`${height}px`);
}
window.visualViewport?.addEventListener('resize',sizeViewport);
window.addEventListener('resize',sizeViewport);
sizeViewport();

async function init() {
  try {
    state.data = await api.bootstrap();
    if (!['#/chat','#/statistics','#/profile'].includes(location.hash)) {
      history.replaceState(null,'','#/' + pageName());
    }
    afterRoute();
  } catch (error) {
    root.innerHTML = `<main id="main" class="initial" tabindex="-1"><h1>SalarySense недоступен</h1><p>${e(error.message)}</p><button class="button primary" type="button">Повторить</button></main>`;
    root.querySelector('button').addEventListener('click',init,{once:true});
  }
}

void init();
