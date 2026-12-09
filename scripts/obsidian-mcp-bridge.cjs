// Local stdio-to-HTTPS bridge; credentials and trust are read from the vault settings.
const fs = require('fs');
const https = require('https');
const readline = require('readline');
const settings = 'X:/demo/HRDEMO-Feishu-HR-Workspace/knowledge/.obsidian/plugins/obsidian-local-rest-api/data.json';
let session;
readline.createInterface({ input: process.stdin }).on('line', line => {
  let message, config;
  try { message = JSON.parse(line); config = JSON.parse(fs.readFileSync(settings, 'utf8')); }
  catch (error) { console.error('Obsidian bridge configuration error:', error.message); return; }
  const headers = { 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream', Authorization: `Bearer ${config.apiKey}` };
  if (session) headers['Mcp-Session-Id'] = session;
  const req = https.request({ hostname: '127.0.0.1', port: config.port, path: '/mcp/', method: 'POST', ca: config.crypto.caCert, headers }, res => {
    session = res.headers['mcp-session-id'] || session;
    let body = ''; res.setEncoding('utf8'); res.on('data', chunk => body += chunk);
    res.on('end', () => {
      if (res.statusCode >= 400) { console.error('Obsidian MCP HTTP status:', res.statusCode); if (message.id !== undefined) process.stdout.write(JSON.stringify({jsonrpc:'2.0', id:message.id, error:{code:-32000,message:'Obsidian MCP HTTP error ' + res.statusCode}})+'\n'); return; }
      if (!body.trim()) return;
      if ((res.headers['content-type'] || '').includes('text/event-stream')) body = body.split(/\r?\n/).filter(x => x.startsWith('data:')).map(x => x.slice(5).trim()).join('');
      try { const data = JSON.parse(body); for (const item of Array.isArray(data) ? data : [data]) process.stdout.write(JSON.stringify(item)+'\n'); }
      catch { console.error('Obsidian MCP returned invalid response'); }
    });
  });
  req.on('error', error => { console.error('Obsidian MCP connection error:', error.message); if (message.id !== undefined) process.stdout.write(JSON.stringify({jsonrpc:'2.0',id:message.id,error:{code:-32000,message:'Obsidian MCP connection failed'}})+'\n'); });
  req.end(JSON.stringify(message));
});
