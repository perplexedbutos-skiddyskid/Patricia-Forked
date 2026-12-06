// glue.js  (used as --pre-js)  turns the Emscripten module into a UCI worker.
var __files = {};
try { __files = JSON.parse(decodeURIComponent(location.hash.slice(1))); } catch (e) {}

Module['locateFile'] = function (path) { return __files[path] || path; };
Module['print'] = function (text) { if (text) postMessage(String(text)); };
Module['printErr'] = function () {};

// Commands that arrive before the engine has started are queued.
var __queue = [], __ready = false;
function __send(line) { Module['ccall']('uci_command', null, ['string'], [line]); }
Module['onRuntimeInitialized'] = function () {
  __ready = true;
  var q = __queue; __queue = [];
  for (var i = 0; i < q.length; i++) __send(q[i]);
};
self.onmessage = function (e) {
  var line = String(e.data);
  if (__ready) __send(line); else __queue.push(line);
};
