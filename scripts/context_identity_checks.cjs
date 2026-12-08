const fs = require('fs'),
  vm = require('vm'),
  assert = require('node:assert/strict');
const context = {};
vm.createContext(context);
vm.runInContext(
  fs.readFileSync(
    require('path').join(__dirname, '../plugin/controller.js'),
    'utf8'
  ),
  context
);
const app = context.ZRA;
const connection = {
  id: 'new-connection',
  provider: 'deepseek',
  base_url: 'https://api.deepseek.com'
};
const choice = {
  id: 'new-choice',
  connection: connection.id,
  model: 'deepseek-flash',
  context_window: 1048576
};
const metric = {
  task_id: 'restored-task',
  event_id: 10979,
  window_tokens: 1048576,
  input_tokens: 333024,
  output_tokens: 701,
  basis: 'provider',
  model: {
    id: 'legacy-connection',
    model_choice: 'legacy-choice',
    provider: 'deepseek',
    base_url: 'https://api.deepseek.com',
    model: 'deepseek-flash',
    api_protocol: 'chat_completions',
    tokenizer_encoding: null
  }
};
app.settings = { connections: [connection] };
app.conversation = 'restored-chat';
app.visibleViews = () => [];
app.selectedModelChoice = () => choice;
app.adoptContextUsage(app.conversation, metric);
assert.equal(
  app.currentContextUsage().usage,
  metric,
  'Restored settings IDs must not hide matching model usage'
);
assert.equal(
  Math.round(
    ((metric.input_tokens + metric.output_tokens) /
      app.currentContextUsage().window) *
      100
  ),
  32
);
function differs(object, key, value) {
  const old = object[key];
  object[key] = value;
  assert.equal(
    app.currentContextUsage().usage,
    null,
    key + ' must invalidate unrelated usage'
  );
  if (old === undefined) delete object[key];
  else object[key] = old;
}
differs(connection, 'provider', 'openai_compatible');
differs(connection, 'base_url', 'https://another.invalid/v1');
differs(connection, 'base_url', 'https://api.deepseek.com/v1');
differs(choice, 'model', 'different-model');
differs(choice, 'api_protocol', 'responses');
differs(choice, 'tokenizer_encoding', 'cl100k_base');
differs(metric.model, 'provider', null);
differs(metric.model, 'base_url', null);
connection.base_url += '///';
assert.equal(app.currentContextUsage().usage, metric);
choice.context_window = 524288;
assert.equal(app.currentContextUsage().window, 524288);
choice.context_window = 1048576;
app.conversation = 'unrelated-chat';
assert.equal(
  app.currentContextUsage().usage,
  null,
  'Usage must stay conversation-scoped'
);
app.conversation = 'restored-chat';
app.adoptContextUsage(app.conversation, {
  ...metric,
  event_id: 10978,
  input_tokens: 0
});
assert.equal(
  app.currentContextUsage().usage.input_tokens,
  333024,
  'Older response must not overwrite saved usage'
);
console.log(
  'PASS: restored model identity, real occupancy, endpoint/provider/protocol/tokenizer isolation, conversation scope, stale events'
);
