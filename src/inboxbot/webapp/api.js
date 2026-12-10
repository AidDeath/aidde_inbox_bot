export const tg = window.Telegram?.WebApp;
export const inTelegram = Boolean(tg?.initData);
const initData = tg?.initData || '';

export async function api(path, { method = 'GET', body } = {}) {
  const headers = { Authorization: 'tma ' + initData };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const res = await fetch(path, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const error = new Error(data.error || `ошибка ${res.status}`);
    error.status = res.status;
    error.auth = res.status === 401;
    throw error;
  }
  return data;
}

export async function fileUrl(id, n = 0) {
  const res = await fetch(`/api/items/${id}/file?n=${n}`, { headers: { Authorization: 'tma ' + initData } });
  if (!res.ok) throw new Error(`файл: ${res.status}`);
  return URL.createObjectURL(await res.blob());
}

export function notify(message) {
  if (inTelegram && tg?.showAlert) tg.showAlert(message);
  else alert(message);
}

export function confirmAsync(message) {
  if (!inTelegram) return Promise.resolve(confirm(message));
  return new Promise(resolve => {
    try {
      tg.showConfirm(message, resolve);
    } catch (e) {
      resolve(confirm(message));
    }
  });
}
