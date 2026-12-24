/* Passkeys (WebAuthn) for the login and account pages: JSON options from the server → the browser's
   passkey dialog → JSON answer back. window.passkeys = { supported, create(options), get(options) }. */
(function () {
  const supported = !!(window.PublicKeyCredential && navigator.credentials && window.isSecureContext);

  const toBytes = (s) => {
    const b64 = s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4);
    return Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  };
  const toB64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)))
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

  function creationOptions(o) {
    if (PublicKeyCredential.parseCreationOptionsFromJSON) return PublicKeyCredential.parseCreationOptionsFromJSON(o);
    return {
      ...o,
      challenge: toBytes(o.challenge),
      user: { ...o.user, id: toBytes(o.user.id) },
      excludeCredentials: (o.excludeCredentials || []).map((c) => ({ ...c, id: toBytes(c.id) })),
    };
  }

  function requestOptions(o) {
    if (PublicKeyCredential.parseRequestOptionsFromJSON) return PublicKeyCredential.parseRequestOptionsFromJSON(o);
    return { ...o, challenge: toBytes(o.challenge),
      allowCredentials: (o.allowCredentials || []).map((c) => ({ ...c, id: toBytes(c.id) })) };
  }

  function answer(cred) {
    if (typeof cred.toJSON === "function") return cred.toJSON();
    const r = cred.response, out = { id: cred.id, rawId: toB64(cred.rawId), type: cred.type, response: {} };
    out.response.clientDataJSON = toB64(r.clientDataJSON);
    if (r.attestationObject) {
      out.response.attestationObject = toB64(r.attestationObject);
      if (r.getTransports) out.response.transports = r.getTransports();
    } else {
      out.response.authenticatorData = toB64(r.authenticatorData);
      out.response.signature = toB64(r.signature);
      if (r.userHandle) out.response.userHandle = toB64(r.userHandle);
    }
    return out;
  }

  window.passkeys = {
    supported,
    async create(options) {
      return answer(await navigator.credentials.create({ publicKey: creationOptions(options) }));
    },
    async get(options) {
      return answer(await navigator.credentials.get({ publicKey: requestOptions(options) }));
    },
  };
})();
