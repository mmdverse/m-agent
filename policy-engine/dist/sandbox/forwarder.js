import { createServer, connect } from 'node:net';
import { writeFileSync } from 'node:fs';
const [socketPath, port, readyFile] = process.argv.slice(2);
if (!socketPath || !port || !readyFile) {
    process.stderr.write('usage: forwarder <unix-socket> <port> <ready-file>\n');
    process.exit(2);
}
const server = createServer((client) => {
    const upstream = connect(socketPath, () => {
        client.pipe(upstream);
        upstream.pipe(client);
    });
    upstream.on('error', () => client.destroy());
    client.on('error', () => upstream.destroy());
});
server.listen(Number(port), '127.0.0.1', () => {
    writeFileSync(readyFile, 'ready');
});
