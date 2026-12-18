// Only parse a pasted link locally. Never open it or include its contents in an error.
export function parseMTProxyLink(text: string) {
  const link = text.trim();
  if (!/^(?:https:\/\/t\.me\/proxy|tg:\/\/proxy)\?/i.test(link)) return null;
  const params = new URLSearchParams(link.slice(link.indexOf('?') + 1));
  const host = params.get('server');
  const port = params.get('port');
  const secret = params.get('secret');
  if (!host || !port || !secret || !/^\d{1,5}$/.test(port) || Number(port) < 1 || Number(port) > 65535
      || ['server', 'port', 'secret'].some(key => params.getAll(key).length !== 1)) return null;
  return { host, port, secret: secret.replaceAll(' ', '+') };
}
