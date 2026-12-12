export async function api(path, options = {}) {
  const config = { ...options };
  if (config.body && typeof config.body !== 'string') config.body = JSON.stringify(config.body);
  config.headers = { 'Content-Type': 'application/json', ...(config.headers || {}) };
  const response = await fetch(path, config);
  let data = {};
  try {
    data = await response.json();
  } catch (error) {
    data = {};
  }
  if (!response.ok) throw new Error(data.error || ('Request failed (' + response.status + ')'));
  return data;
}