// Director exchanges complete, host-only WebRTC descriptions through the clipboard.
const CHANNEL = 'director-live-v1';
const MAX_CODE_LENGTH = 16 * 1024;
const MAX_MESSAGE_BYTES = 5 * 1024 * 1024;
const MAX_QUEUED_BYTES = 2 * MAX_MESSAGE_BYTES;
const HEADER_BYTES = 8;
const CHUNK_BYTES = 16 * 1024 - HEADER_BYTES;
const BUFFER_HIGH = 256 * 1024;
const BUFFER_LOW = 64 * 1024;
const GATHER_TIMEOUT_MS = 8000;
const CONNECT_TIMEOUT_MS = 90000;
const DRAIN_TIMEOUT_MS = 10000;
const CLOSE_TIMEOUT_MS = 2000;

function isLocalAddress(address) {
  if (/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}\.local$/i.test(address)) return true;
  if (/^(?:0|[1-9]\d{0,2})(?:\.(?:0|[1-9]\d{0,2})){3}$/.test(address)) {
    const octets = address.split('.').map(Number);
    if (octets.some(value => value > 255)) return false;
    const [first, second] = octets;
    return first === 10 || first === 127 || (first === 172 && second >= 16 && second <= 31)
      || (first === 192 && second === 168) || (first === 169 && second === 254);
  }
  if (address === '::1') return true;
  const halves = address.split('::');
  if (halves.length > 2 || !/^(?:f[cd][a-f0-9]{2}|fe[89ab][a-f0-9]):/i.test(address)) return false;
  const parts = halves.flatMap(part => part ? part.split(':') : []);
  return parts.every(part => /^[\da-f]{1,4}$/i.test(part))
    && (halves.length === 2 ? parts.length < 8 : parts.length === 8);
}

function isHostCandidate(line) {
  const match = /^a=candidate:[A-Za-z0-9+/]{1,32} 1 udp (\d{1,10}) (\S{1,64}) ([1-9]\d{0,4}) typ host((?: (?:generation|network-id|network-cost) \d{1,10}| ufrag [A-Za-z0-9+/]{4,256})*)$/i.exec(line);
  return Boolean(match && Number(match[1]) <= 0xffffffff && Number(match[3]) <= 65535
    && isLocalAddress(match[2]));
}

const DESCRIPTION_LINES = [
  ['version', /^v=0$/],
  ['origin', /^o=[\w.-]{1,64} \d{1,20} \d{1,20} IN IP4 (?:127\.0\.0\.1|0\.0\.0\.0)$/],
  ['session', /^s=-$/],
  ['time', /^t=0 0$/],
  ['connection', /^c=IN IP4 0\.0\.0\.0$/],
  ['iceUser', /^a=ice-ufrag:[A-Za-z0-9+/]{4,256}$/],
  ['icePassword', /^a=ice-pwd:[A-Za-z0-9+/]{22,256}$/],
  ['fingerprint', /^a=fingerprint:sha-256 [\da-f]{2}(?::[\da-f]{2}){31}$/i],
  ['sctp', /^a=sctp-port:5000$/],
  ['bundle', /^a=group:BUNDLE [\w-]{1,32}$/],
  ['mid', /^a=mid:[\w-]{1,32}$/],
  ['options', /^a=ice-options:trickle(?: renomination)?$/],
  ['size', /^a=max-message-size:(?:0|[1-9]\d{0,8})$/],
  ['msid', /^a=msid-semantic: ?WMS(?: \*)?$/],
  ['extmaps', /^a=extmap-allow-mixed$/],
  ['direction', /^a=sendrecv$/],
  ['endOfCandidates', /^a=end-of-candidates$/],
];

function validateDescription(sdp, type, local = false) {
  if (!sdp || sdp.length > MAX_CODE_LENGTH || /[^\x20-\x7e\r\n]/.test(sdp)) {
    throw new Error('This Director connection code is invalid.');
  }
  const setup = type === 'offer' ? /^a=setup:actpass$/ : /^a=setup:(?:active|passive)$/;
  const lines = [];
  const seen = new Map();
  let candidates = 0;
  for (let line of sdp.trimEnd().split(/\r?\n/)) {
    if (local && /^m=application \d+ UDP\/DTLS\/SCTP webrtc-datachannel$/.test(line)) {
      line = 'm=application 9 UDP/DTLS/SCTP webrtc-datachannel';
    }
    if (local && /^c=IN IP[46] \S+$/.test(line)) line = 'c=IN IP4 0.0.0.0';
    if (line.startsWith('a=candidate:')) {
      if (local && !isHostCandidate(line)) continue;
      if (!seen.has('data') || !isHostCandidate(line) || ++candidates > 32) {
        throw new Error('This code contains an invalid local network route.');
      }
    } else {
      const kind = line === 'm=application 9 UDP/DTLS/SCTP webrtc-datachannel' ? 'data'
        : setup.test(line) ? 'setup'
        : DESCRIPTION_LINES.find(([, pattern]) => pattern.test(line))?.[0];
      if (!kind || seen.has(kind)) throw new Error('This Director connection code is invalid.');
      seen.set(kind, line);
    }
    lines.push(line);
  }
  const required = ['version', 'origin', 'session', 'time', 'connection', 'iceUser',
    'icePassword', 'fingerprint', 'sctp', 'mid', 'data', 'setup'];
  const maxPacketBytes = Number(seen.get('size')?.split(':')[1] ?? 65536);
  if (required.some(kind => !seen.has(kind)) || (maxPacketBytes > 0 && maxPacketBytes < 16 * 1024)
    || (seen.has('bundle') && seen.get('bundle').slice(15) !== seen.get('mid').slice(6))) {
    throw new Error('This Director connection code is invalid.');
  }
  if (!candidates) throw new Error('Director could not find a local network route in this code.');
  return lines.join('\r\n') + '\r\n';
}

function encodeCode(type, sdp) {
  const data = btoa(validateDescription(sdp, type, true)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const code = `${CHANNEL}.${type}.${data}`;
  if (code.length > MAX_CODE_LENGTH) throw new Error('The Director connection code is too large.');
  return code;
}

function decodeCode(code, type) {
  const prefix = `${CHANNEL}.${type}.`;
  if (typeof code !== 'string' || code.length > MAX_CODE_LENGTH) {
    throw new Error(`Paste a valid Director ${type} code.`);
  }
  const value = code.trim();
  const data = value.slice(prefix.length);
  if (!value.startsWith(prefix) || !/^[\w-]+$/.test(data)) {
    throw new Error(`Paste a valid Director ${type} code.`);
  }
  let sdp;
  try {
    sdp = atob(data.replace(/-/g, '+').replace(/_/g, '/'));
  } catch {
    throw new Error(`Paste a valid Director ${type} code.`);
  }
  return {type, sdp: validateDescription(sdp, type)};
}

function waitForState(target, event, ready, signal, timeout, timeoutMessage) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => finish(new Error(timeoutMessage)), timeout);
    function finish(error) {
      clearTimeout(timer);
      target.removeEventListener(event, check);
      signal.removeEventListener('abort', aborted);
      if (error) reject(error);
      else resolve();
    }
    function aborted() {
      finish(new Error('The Director connection was closed.'));
    }
    function check() {
      if (signal.aborted) aborted();
      else if (ready()) finish();
    }
    target.addEventListener(event, check);
    signal.addEventListener('abort', aborted, {once: true});
    check();
  });
}

function makePeer(handlers = {}) {
  if (handlers.signal?.aborted) throw new Error('The Director connection was canceled.');
  if (typeof RTCPeerConnection !== 'function') {
    throw new Error('This browser does not support direct Director connections.');
  }
  const connection = new RTCPeerConnection({iceServers: []});
  const controller = new AbortController();
  const {signal} = controller;
  let channel;
  let connectionTimer;
  let opened = false;
  let received;
  let receivedBytes = 0;
  let queuedBytes = 0;
  let sendQueue = Promise.resolve();

  function close(reason = 'The Director connection was closed.', {notify = true, tellPeer = true} = {}) {
    if (signal.aborted) return;
    controller.abort();
    clearTimeout(connectionTimer);
    received = undefined;
    handlers.signal?.removeEventListener('abort', cancel);
    if (tellPeer && channel?.readyState === 'open') {
      // A zero header ends the session even if the peer was assembling a message.
      try { channel.send(new ArrayBuffer(HEADER_BYTES)); } catch { /* Best-effort notification. */ }
      const timeout = setTimeout(() => connection.close(), CLOSE_TIMEOUT_MS);
      channel.addEventListener('close', () => {
        clearTimeout(timeout);
        connection.close();
      }, {once: true});
    } else {
      channel?.close();
      connection.close();
    }
    if (notify) handlers.onClose?.(reason);
  }

  function cancel() {
    close('The Director connection was canceled.');
  }

  function startConnectionTimer() {
    if (opened || signal.aborted || connectionTimer) return;
    connectionTimer = setTimeout(() => close('Director could not connect to the other device on the local network.'), CONNECT_TIMEOUT_MS);
  }

  function receive(packet) {
    if (signal.aborted) return;
    let message;
    try {
      if (!(packet instanceof ArrayBuffer) || packet.byteLength < HEADER_BYTES
        || packet.byteLength > HEADER_BYTES + CHUNK_BYTES) throw new Error('Invalid packet');
      const header = new DataView(packet);
      const size = header.getUint32(0);
      const offset = header.getUint32(4);
      const chunk = new Uint8Array(packet, HEADER_BYTES);
      if (size === 0 && offset === 0 && chunk.byteLength === 0) {
        close('The other device ended the Director connection.', {tellPeer: false});
        return;
      }
      if (size === 0 || size > MAX_MESSAGE_BYTES || offset !== receivedBytes
        || (received && received.byteLength !== size)
        || chunk.byteLength !== Math.min(CHUNK_BYTES, size - offset)) throw new Error('Invalid packet');
      received ??= new Uint8Array(size);
      received.set(chunk, offset);
      receivedBytes += chunk.byteLength;
      if (receivedBytes < size) return;
      message = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(received));
      received = undefined;
      receivedBytes = 0;
      if (!message || typeof message !== 'object' || Array.isArray(message)) throw new Error('Invalid message');
    } catch {
      close('The other device sent an invalid Director message.');
      return;
    }
    handlers.onMessage?.(message);
  }

  function useChannel(next) {
    if (signal.aborted || channel || next.label !== CHANNEL || next.protocol !== ''
      || !next.ordered || next.maxPacketLifeTime !== null || next.maxRetransmits !== null) {
      next.close();
      close('The other device offered an invalid Director data channel.');
      return;
    }
    channel = next;
    channel.binaryType = 'arraybuffer';
    channel.bufferedAmountLowThreshold = BUFFER_LOW;
    function open() {
      if (signal.aborted || opened) return;
      opened = true;
      clearTimeout(connectionTimer);
      handlers.onOpen?.();
    }
    channel.addEventListener('open', open);
    channel.addEventListener('message', event => receive(event.data));
    channel.addEventListener('close', () => close('The other device ended the Director connection.'));
    channel.addEventListener('error', () => close('The Director connection was interrupted.'));
    if (channel.readyState === 'open') open();
  }

  async function send(message) {
    if (signal.aborted || channel?.readyState !== 'open') throw new Error('The Director connection is not open.');
    if (!message || typeof message !== 'object' || Array.isArray(message)) {
      throw new Error('Director messages must be JSON objects.');
    }
    const json = JSON.stringify(message);
    if (!json?.startsWith('{')) throw new Error('Director messages must be JSON objects.');
    const bytes = new TextEncoder().encode(json);
    if (bytes.byteLength > MAX_MESSAGE_BYTES) throw new Error('This Director message exceeds 5 MiB.');
    if (queuedBytes + bytes.byteLength > MAX_QUEUED_BYTES) throw new Error('The Director connection send queue is full.');
    queuedBytes += bytes.byteLength;
    const job = sendQueue.then(async () => {
      for (let offset = 0; offset < bytes.byteLength; offset += CHUNK_BYTES) {
        if (channel.bufferedAmount >= BUFFER_HIGH) {
          await waitForState(channel, 'bufferedamountlow', () => channel.bufferedAmount <= BUFFER_LOW,
            signal, DRAIN_TIMEOUT_MS, 'The other device stopped receiving Director messages.');
        }
        if (signal.aborted || channel.readyState !== 'open') throw new Error('The Director connection was closed.');
        const chunk = bytes.subarray(offset, offset + CHUNK_BYTES);
        const packet = new ArrayBuffer(HEADER_BYTES + chunk.byteLength);
        const header = new DataView(packet);
        header.setUint32(0, bytes.byteLength);
        header.setUint32(4, offset);
        new Uint8Array(packet, HEADER_BYTES).set(chunk);
        channel.send(packet);
      }
    }).catch(error => {
      close('The Director connection could not complete the message transfer.');
      throw error;
    }).finally(() => { queuedBytes -= bytes.byteLength; });
    sendQueue = job.catch(() => {});
    return job;
  }

  async function localCode(description) {
    await connection.setLocalDescription(description);
    await waitForState(connection, 'icegatheringstatechange', () => connection.iceGatheringState === 'complete',
      signal, GATHER_TIMEOUT_MS, 'Director timed out while finding a local network route.');
    return encodeCode(description.type, connection.localDescription?.sdp);
  }

  handlers.signal?.addEventListener('abort', cancel, {once: true});
  connection.addEventListener('connectionstatechange', () => {
    if (connection.connectionState === 'failed') close('Director could not connect to the other device on the local network.');
  });
  connection.addEventListener('datachannel', event => useChannel(event.channel));
  return {connection, useChannel, localCode, startConnectionTimer, send, close};
}

export async function offerPeer(handlers) {
  const peer = makePeer(handlers);
  const {connection} = peer;
  try {
    peer.useChannel(connection.createDataChannel(CHANNEL));
    const code = await peer.localCode(await connection.createOffer());
    let accepting = false;
    return {
      code,
      async accept(answerCode) {
        if (accepting || connection.signalingState !== 'have-local-offer') {
          throw new Error('This Director offer is no longer waiting for an answer.');
        }
        const answer = decodeCode(answerCode, 'answer');
        accepting = true;
        try {
          await connection.setRemoteDescription(answer);
          peer.startConnectionTimer();
        } finally {
          accepting = false;
        }
      },
      send: peer.send,
      close: () => peer.close(),
    };
  } catch (error) {
    peer.close(undefined, {notify: false});
    throw error;
  }
}

export async function answerPeer(offerCode, handlers) {
  const offer = decodeCode(offerCode, 'offer');
  const peer = makePeer(handlers);
  const {connection} = peer;
  try {
    await connection.setRemoteDescription(offer);
    const code = await peer.localCode(await connection.createAnswer());
    peer.startConnectionTimer();
    return {code, send: peer.send, close: () => peer.close()};
  } catch (error) {
    peer.close(undefined, {notify: false});
    throw error;
  }
}
