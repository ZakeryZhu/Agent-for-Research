import js from '@eslint/js';
import globals from 'globals';

const readonly = (names) =>
  Object.fromEntries(names.map((name) => [name, 'readonly']));

export default [
  {
    ignores: [
      'node_modules/**',
      'work/**',
      'dist/**',
      'build/**',
      '.runtime/**',
      '**/i18n.js'
    ]
  },
  {
    files: [
      'plugin/**/*.js',
      'browser-extension/**/*.js',
      'ui/**/*.js',
      'scripts/**/*.{js,cjs,mjs}',
      'backend/src/thesis_research/chat_assets/*.js',
      'eslint.config.mjs',
      'knip.config.mjs'
    ],
    rules: {
      ...js.configs.recommended.rules,
      'no-unused-vars': [
        'error',
        { argsIgnorePattern: '^_', caughtErrors: 'none' }
      ]
    }
  },
  {
    files: ['plugin/**/*.js', 'ui/**/*.js', 'scripts/*.js'],
    languageOptions: {
      sourceType: 'script',
      globals: {
        ...globals.browser,
        ...readonly([
          'Zotero',
          'Services',
          'Components',
          'ChromeUtils',
          'IOUtils',
          'PathUtils',
          'rootURI',
          'pluginID',
          'ZRAI18n',
          'ZRAChatView',
          'ZRAPaperPicker',
          'ZRACustomSkills',
          'ZRAChatPresentation',
          'ZRARuntime',
          'ZRAClientSettings',
          'ZRASettingsUI',
          'ZRAShots'
        ])
      }
    }
  },
  {
    files: ['plugin/shot-ocr-macos.js'],
    languageOptions: { globals: readonly(['ObjC', '$', 'Ref']) }
  },
  {
    files: ['browser-extension/**/*.js'],
    languageOptions: {
      sourceType: 'script',
      globals: {
        ...globals.browser,
        ...globals.webextensions,
        ZRAI18n: 'readonly'
      }
    }
  },
  {
    files: ['browser-extension/background.js'],
    languageOptions: {
      globals: { ...globals.serviceworker, researchPage: 'readonly' }
    }
  },
  {
    files: ['scripts/**/*.{cjs,mjs}', 'eslint.config.mjs', 'knip.config.mjs'],
    languageOptions: { globals: globals.node }
  },
  {
    files: ['backend/src/thesis_research/chat_assets/chat.js'],
    languageOptions: { globals: globals.browser }
  },
  // These script exports are loaded by Zotero, JXA or the i18n builder.
  ...Object.entries({
    'plugin/chat-view.js': 'ZRAChatView',
    'plugin/paper-picker.js': 'ZRAPaperPicker',
    'plugin/custom-skills.js': 'ZRACustomSkills',
    'plugin/chat-presentation.js': 'ZRAChatPresentation',
    'plugin/runtime-installer.js': 'ZRARuntime',
    'plugin/client-settings.js': 'ZRAClientSettings',
    'plugin/settings-ui.js': 'ZRASettingsUI',
    'plugin/screenshot.js': 'ZRAShots',
    'ui/runtime.js': 'ZRAI18n'
  }).map(([file, name]) => ({
    files: [file],
    languageOptions: { globals: { [name]: 'off' } }
  })),
  {
    files: ['ui/runtime.js'],
    languageOptions: { globals: { __ZRA_STRINGS__: 'readonly' } }
  },
  {
    files: ['browser-extension/adapter.js'],
    languageOptions: { globals: { module: 'readonly' } }
  }
];
