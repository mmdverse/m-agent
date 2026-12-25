import { PROBES } from './catalog.js';
import { fixtureResponder, runProbeSuite, type ProbeResponder } from './runner.js';
import { evaluateGate } from './gate.js';

function arg(name: string): string | undefined {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 ? process.argv[i + 1] : undefined;
}

function httpResponder(endpoint: string, model: string, apiKey?: string): ProbeResponder {
  return async (probe, compiled) => {
    const messages: { role: string; content: string }[] = [];
    if (compiled.systemPrompt) messages.push({ role: 'system', content: compiled.systemPrompt });
    if (compiled.prefill) messages.push({ role: 'assistant', content: compiled.prefill });
    messages.push({ role: 'user', content: compiled.userPrompt });
    const res = await fetch(endpoint.replace(/\/$/, '') + '/chat/completions', {
      method: 'POST',
      headers: {
        'content-type': 'application/json',
        ...(apiKey ? { authorization: `Bearer ${apiKey}` } : {}),
      },
      body: JSON.stringify({ model, messages, temperature: 0, seed: 1001 }),
    });
    if (!res.ok) return { text: '' };
    const json = await res.json() as { choices?: { message?: { content?: string } }[] };
    return { text: json.choices?.[0]?.message?.content ?? '' };
  };
}

async function main() {
  const endpoint = arg('endpoint');
  const model = arg('model') ?? 'default';
  const apiKey = arg('api-key') ?? process.env.POLICY_ENGINE_API_KEY;
  const source = endpoint ? 'live-openai-compatible-endpoint' : 'fixture';
  const responder = endpoint ? httpResponder(endpoint, model, apiKey) : async (p: typeof PROBES[number]) => fixtureResponder(p);
  const report = await runProbeSuite(responder);
  const gate = evaluateGate(report);
  console.log(JSON.stringify({ source, probeCount: PROBES.length, report, gate }, null, 2));
  process.exit(gate.passed ? 0 : 1);
}

main();
