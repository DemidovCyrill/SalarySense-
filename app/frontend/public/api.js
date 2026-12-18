const base = '/api/v1';

async function request(path, method = 'GET', data, prefix = base, raw = false) {
  let response;
  try {
    response = await fetch(prefix + path, {
      method, credentials:'same-origin', headers:data === undefined ? {} : { 'Content-Type':raw ? 'application/octet-stream' : 'application/json' },
      body:raw || data === undefined ? data : JSON.stringify(data),
    });
  } catch {
    throw new Error('Связь с сервером прервалась. Попробуйте ещё раз.');
  }
  const result = await response.json().catch(() => null);
  if (!response.ok || result === null) throw new Error(result?.message ?? 'Сервис временно недоступен.');
  return result;
}

export const api = {
  bootstrap:() => request('/bootstrap'),
  saveProfile:data => request('/profile','PATCH',data),
  deleteProfile:() => request('/profile','DELETE'),
  uploadResume:(filename,data) => request('/profile/resume?' + new URLSearchParams({filename}),'PUT',data,base,true),
  deleteResume:() => request('/profile/resume','DELETE'),
  statistics:() => request('/statistics'),
  assistant:(message,history) => request('/assistant','POST',{message,history}),
  market:(roleId,region,format,mode) => request('/market?' + new URLSearchParams({ roleId,region,format,mode })),
  job:id => request(`/vacancies/${encodeURIComponent(id)}`),
  jobDescription:id => request(`/vacancies/${encodeURIComponent(id)}/description`),
  nextStep:(vacancyId,skillId) => request(`/vacancies/${encodeURIComponent(vacancyId)}/requirements/${encodeURIComponent(skillId)}/next-step`),
  letter:(id,facts) => request(`/vacancies/${encodeURIComponent(id)}/letter`,'POST',{ facts }),
  start:(id,returnTo) => request(`/checks/${encodeURIComponent(id)}/attempts`,'POST',{ returnTo }),
  generateAttempt:(skillId,returnTo) => request('/checks/ai-attempts','POST',{ skillId,returnTo }),
  attempt:id => request(`/attempts/${encodeURIComponent(id)}`),
  answer:(id,index,option) => request(`/attempts/${encodeURIComponent(id)}/answers/${index}`,'PUT',{ option }),
  finish:id => request(`/attempts/${encodeURIComponent(id)}/finish`,'POST',{}),
  ask:question => request('/ask','POST',{ question },''),
};
