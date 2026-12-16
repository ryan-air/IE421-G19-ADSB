const {spawn} = require('node:child_process');
const {join} = require('node:path');
const {createInterface} = require('node:readline');

async function startWorkbench(dashboardPort, workbenchPort, {script, build}) {
  if (!Number.isInteger(dashboardPort) || dashboardPort < 1 || dashboardPort > 65535 ||
      dashboardPort === workbenchPort) {
    throw new Error('PORT must be a valid dashboard port distinct from the IQ Workbench port.');
  }

  const localUrl = 'http://127.0.0.1:' + workbenchPort;
  const ownProcessGroup = process.platform !== 'win32';
  const workbench = spawn(process.env.PYTHON || 'python3', [
    script, '--build', build, '--output', join(__dirname, 'workbench-runs'), ...process.argv.slice(2),
    '--port', String(workbenchPort),
    '--dashboard-origin', 'http://127.0.0.1:' + dashboardPort,
    '--dashboard-origin', 'http://localhost:' + dashboardPort
  ], {detached: ownProcessGroup, stdio: ['ignore', 'pipe', 'inherit']});

  process.once('exit', () => {
    if (!workbench.pid) return;
    try {
      if (ownProcessGroup) process.kill(-workbench.pid, 'SIGTERM');
      else workbench.kill();
    } catch (error) {
      if (error.code !== 'ESRCH') console.error('Could not stop IQ Workbench:', error.message);
    }
  });
  process.once('SIGINT', () => process.exit(130));
  process.once('SIGTERM', () => process.exit(143));

  // The Workbench prints its address after its HTTP listener has bound the port.
  const lines = createInterface({input: workbench.stdout});
  await new Promise((resolve, reject) => {
    let ready = false;
    const timeout = setTimeout(() => reject(new Error('IQ Workbench did not start within 15 seconds.')), 15_000);
    lines.on('line', (line) => {
      if (line === 'Open ' + localUrl && !ready) {
        ready = true;
        clearTimeout(timeout);
        console.log('IQ Workbench ready at ' + localUrl);
        resolve();
      } else {
        console.log(line);
      }
    });
    workbench.once('error', (error) => {
      clearTimeout(timeout);
      reject(error);
    });
    workbench.once('exit', (code, signal) => {
      clearTimeout(timeout);
      const error = new Error('IQ Workbench exited (' + (signal || code) + ').');
      if (ready) {
        console.error(error.message);
        process.exit(1);
      }
      reject(error);
    });
  });
}

module.exports = {startWorkbench};
