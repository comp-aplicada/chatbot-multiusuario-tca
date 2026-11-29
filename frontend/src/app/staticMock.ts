const WORKER_URL = '/mock-sw.js'
const CONTROL_TIMEOUT_MS = 3000

function waitForController(container: ServiceWorkerContainer): Promise<boolean> {
  if (container.controller) {
    return Promise.resolve(true)
  }
  return new Promise((resolve) => {
    const timer = window.setTimeout(() => resolve(Boolean(container.controller)), CONTROL_TIMEOUT_MS)
    container.addEventListener(
      'controllerchange',
      () => {
        window.clearTimeout(timer)
        resolve(true)
      },
      { once: true },
    )
  })
}

export async function startStaticMock(): Promise<void> {
  if (!('serviceWorker' in navigator)) {
    throw new Error('Service workers are required for the static demo')
  }
  const container = navigator.serviceWorker
  await container.register(WORKER_URL, { scope: '/' })
  await container.ready
  if (await waitForController(container)) {
    return
  }
  window.location.reload()
  await new Promise<never>(() => undefined)
}
