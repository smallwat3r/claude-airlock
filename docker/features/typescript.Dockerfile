# claude-feat: typescript
# claude-feat-md: TypeScript: typescript-language-server and tsc 6, a project's own typescript in node_modules is used when it has one
# claude-feat-lsp: {"typescript": {"command": "typescript-language-server", "args": ["--stdio"], "extensionToLanguage": {".ts": "typescript", ".tsx": "typescriptreact", ".js": "javascript", ".jsx": "javascriptreact", ".mts": "typescript", ".cts": "typescript", ".mjs": "javascript", ".cjs": "javascript"}}}

# From npm, named in typescript/package.json and locked in
# typescript/package-lock.json, by version and checksum, installed without
# the scripts of the packages, their commands put where npm install -g puts
# them. The server drives tsserver, which TypeScript 7, the native rewrite,
# no longer ships: with 7 the server starts and answers nothing. So
# TypeScript stays on 6 and is not refreshed by update-pins.py (NPM_HELD),
# move it by hand once the server supports 7. It is only the fallback
# anyway, the server prefers the typescript of the project it is opened in.
COPY typescript/package.json typescript/package-lock.json /opt/typescript/
RUN cd /opt/typescript \
    && npm ci --ignore-scripts --omit=dev --no-audit --no-fund \
    && ln -s /opt/typescript/node_modules/.bin/typescript-language-server \
    /opt/typescript/node_modules/.bin/tsc \
    /opt/typescript/node_modules/.bin/tsserver /usr/local/bin/ \
    && npm cache clean --force
