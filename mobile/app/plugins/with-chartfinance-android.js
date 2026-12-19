const { mkdir, writeFile } = require('node:fs/promises');
const { join } = require('node:path');
const { AndroidConfig, withAndroidManifest, withAppBuildGradle, withDangerousMod } = require('expo/config-plugins');

const policy = `<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
    <base-config cleartextTrafficPermitted="false" />
    <domain-config cleartextTrafficPermitted="true">
        <domain includeSubdomains="false">127.0.0.1</domain>
    </domain-config>
</network-security-config>
`;

module.exports = function withChartFinanceAndroid(config) {
  config = withAndroidManifest(config, (mod) => {
    const app = AndroidConfig.Manifest.getMainApplicationOrThrow(mod.modResults);
    app.$['android:networkSecurityConfig'] = '@xml/chartfinance_network';
    return mod;
  });

  config = withAppBuildGradle(config, (mod) => {
    const argument = '-DCMAKE_OBJECT_PATH_MAX=200';
    if (!mod.modResults.contents.includes(argument)) {
      // Ninja on Windows cannot stat some of React Native's generated object paths.
      mod.modResults.contents = mod.modResults.contents.replace(/defaultConfig\s*\{/, `$&
        externalNativeBuild {
            cmake {
                arguments "${argument}"
            }
        }`);
    }
    return mod;
  });

  return withDangerousMod(config, ['android', async (mod) => {
    const resources = join(mod.modRequest.platformProjectRoot, 'app', 'src', 'main', 'res', 'xml');
    await mkdir(resources, { recursive: true });
    await writeFile(join(resources, 'chartfinance_network.xml'), policy);
    return mod;
  }]);
};
