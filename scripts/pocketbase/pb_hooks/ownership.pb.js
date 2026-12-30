// Only the trusted DeepTutor backend holds the PocketBase admin credential.
// Untrusted DeepTutor clients never call these routes or choose their scope.
routerAdd("GET", "/api/deeptutor/ownership/v1/status", (c) => {
    const { assertReady } = require(__hooks + "/ownership.js");
    $app.dao().runInTransaction(assertReady);
    return c.json(200, { version: 1, ready: true });
}, $apis.requireAdminAuth());

routerAdd("POST", "/api/deeptutor/ownership/v1/install", (c) => {
    const { install } = require(__hooks + "/ownership.js");
    $app.dao().runInTransaction(install);
    return c.json(200, { version: 1, ready: true });
}, $apis.requireAdminAuth());

routerAdd("POST", "/api/deeptutor/ownership/v1/write", (c) => {
    const { write } = require(__hooks + "/ownership.js");
    const input = $apis.requestInfo(c).data;
    let reply;
    $app.dao().runInTransaction((tx) => { reply = write(tx, input); });
    return c.json(reply.status, reply.body);
}, $apis.requireAdminAuth());
