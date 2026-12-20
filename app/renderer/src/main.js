"use strict";

// Renderer entry point for the bundled app.js.
// The existing Dashboard implementation is kept intact as the legacy module
// and the new shell (sidebar + hash router + page host) is layered on top.

require("./legacy/dashboard");
require("./shell/app");
