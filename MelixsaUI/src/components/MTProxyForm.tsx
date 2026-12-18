import { useState } from 'react';
import { Activity, CheckCircle2, CircleAlert, Network } from 'lucide-react';
import { useI18n } from '../i18n';
import { request } from '../lib/bridge';
import { parseMTProxyLink } from '../lib/mtproxy';
import type { SettingsPatch, Snapshot } from '../types';
import { Button, SettingRow, Toggle } from './ui';
import './mtproxy.css';

type Props = {
  data: Snapshot;
  disabled: boolean;
  busy: boolean;
  save: (patch: SettingsPatch) => Promise<boolean>;
};

export function MTProxyForm({ data, disabled, busy, save }: Props) {
  const { t, localize } = useI18n();
  const proxy = data.mtproxy;
  const [enabled, setEnabled] = useState(proxy.enabled);
  const [host, setHost] = useState(proxy.host);
  const [port, setPort] = useState(String(proxy.port));
  const [secret, setSecret] = useState('');
  const [invalidLink, setInvalidLink] = useState(false);
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<{ latency: number } | { error: string } | null>(null);
  const online = data.connection !== 'offline' && data.connection !== 'error';
  const locked = disabled || online || proxy.managed || testing;
  const draft = { enabled: true as const, host: host.trim(), port: Number(port), secret: secret.trim() };
  const canTest = enabled && !disabled && !online && !testing && !invalidLink &&
    !!draft.host && Number.isInteger(draft.port) && draft.port > 0 && draft.port <= 65535 &&
    (!!draft.secret || proxy.has_secret);
  const dirty = enabled !== proxy.enabled || (enabled &&
    (host.trim() !== proxy.host || Number(port) !== proxy.port || !!secret.trim()));

  async function testProxy() {
    if (!canTest) return;
    setTesting(true);
    setResult(null);
    try {
      const { latency_ms } = await request<{ latency_ms: number }>('test_mtproxy', proxy.managed ? {} : draft);
      setResult({ latency: latency_ms });
    } catch (error) {
      setResult({ error: String(error instanceof Error ? error.message : error) });
    } finally {
      setTesting(false);
    }
  }

  return <section className="panel settings-panel">
    <div className="settings-panel-title"><Network size={18} /><h2>{t("Proxy Telegram")}</h2></div>
    <SettingRow title={t("Usa MTProxy")} description={t("Instrada il login e la sessione Telegram attraverso il proxy. Gli altri servizi mantengono la connessione abituale.")}>
      <Toggle label={t("Usa MTProxy")} checked={enabled} disabled={locked} onChange={value => {
        setEnabled(value);
        setResult(null);
        setInvalidLink(false);
        if (!value) setSecret('');
      }} />
    </SettingRow>
    {proxy.invalid && <p className="validation" role="alert">{t("Configurazione MTProxy non valida.")}</p>}
    {proxy.managed ? <p className="module-footnote">{t("MTProxy è gestito dalle variabili di ambiente del sistema.")}</p>
      : online && <p className="module-footnote">{t("Arresta Melixsa prima di modificare MTProxy.")}</p>}
    <form autoComplete="off" onChange={() => setResult(null)} onSubmit={async event => {
      event.preventDefault();
      if (locked || !dirty || (enabled && invalidLink)) return;
      const saved = await save({ mtproxy: enabled ? draft : { enabled: false } });
      if (saved) setSecret('');
    }}>
      {enabled ? <>
        <p className="panel-description">{t("Inserisci i dati oppure incolla un link t.me/proxy o tg://proxy nel campo Server.")}</p>
        <div className="form-two-cols">
          <label className="field">
            <span>{t("Server")}</span>
            <input value={host} placeholder="proxy.example.org" maxLength={253} spellCheck={false} required disabled={locked}
              onChange={event => { setHost(event.target.value); setInvalidLink(false); }}
              onPaste={event => {
                const text = event.clipboardData.getData('text');
                if (!text.includes('://') && !text.includes('?')) return;
                event.preventDefault();
                setResult(null);
                const link = parseMTProxyLink(text);
                setInvalidLink(!link);
                if (!link) return;
                setHost(link.host);
                setPort(link.port);
                setSecret(link.secret);
              }} />
          </label>
          <label className="field">
            <span>{t("Porta")}</span>
            <input type="number" min={1} max={65535} value={port} required disabled={locked}
              onChange={event => setPort(event.target.value)} />
          </label>
        </div>
        {invalidLink && <p className="validation" role="alert">{t("Link MTProxy non valido. Verifica server, porta e chiave.")}</p>}
        <label className="field" style={{ marginTop: 20 }}>
          <span>{t("Chiave segreta")}</span>
          <input type="password" autoComplete="new-password" spellCheck={false} maxLength={400}
            value={secret} onChange={event => setSecret(event.target.value)} required={!proxy.has_secret}
            disabled={locked} placeholder={proxy.has_secret ? '••••••••••••••••' : ''} />
          <small>{proxy.has_secret ? t("Lascia vuoto per conservare la chiave salvata nel file .env.")
            : t("La chiave viene salvata nel file .env locale.")}</small>
        </label>
        {!online && <div className="mtproxy-test">
          <Button type="button" variant="secondary" disabled={!canTest} loading={testing} onClick={testProxy}>
            {!testing && <Activity size={15} />}
            {testing ? t("Test in corso…") : t("Testa proxy")}
          </Button>
          <div role="status" aria-live="polite">
            {testing ? t("Attendo la risposta di Telegram…")
              : result && 'latency' in result
                ? <span className="mtproxy-success"><CheckCircle2 size={15} />{t("Proxy funzionante · {ms} ms", { ms: result.latency })}</span>
                : result
                  ? <span className="mtproxy-error"><CircleAlert size={15} />{localize(result.error)}</span>
                  : t("Misura la latenza senza salvare i dati o accedere all’account.")}
          </div>
        </div>}
      </> : <p className="panel-description">{t("Connessione diretta a Telegram. I dati del proxy salvati nel file .env restano disponibili.")}</p>}
      <div className="form-footer">
        <span>{dirty ? t("Hai delle modifiche da salvare") : t("Tutto aggiornato")}</span>
        <Button type="submit" disabled={locked || !dirty || invalidLink} loading={busy}>{t("Salva modifiche")}</Button>
      </div>
    </form>
  </section>;
}
