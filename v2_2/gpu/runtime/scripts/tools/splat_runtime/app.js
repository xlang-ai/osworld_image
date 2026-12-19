import * as pc from 'playcanvas';

// Served only to the renderer's own headless browser by worker.mjs.
const canvas = document.querySelector('canvas');
const device = await pc.createGraphicsDevice(canvas, {
    deviceTypes: [pc.DEVICETYPE_WEBGL2], antialias: false
});
const options = new pc.AppOptions();
options.graphicsDevice = device;
options.componentSystems = [pc.CameraComponentSystem, pc.GSplatComponentSystem];
options.resourceHandlers = [pc.GSplatHandler, pc.TextureHandler];
const app = new pc.AppBase(canvas);
app.init(options);
// Sorting is asynchronous. Continuous drawing wastes GPU work while it runs.
app.autoRender = false;
app.start();
const spec = await fetch('/spec').then(r => r.json());
app.setCanvasResolution(pc.RESOLUTION_FIXED, spec.width, spec.height);
const camera = new pc.Entity('camera');
camera.addComponent('camera', {fov: spec.fov, nearClip: 0.01, farClip: 100});
app.root.addChild(camera);
const asset = new pc.Asset('private-splat', 'gsplat', {url: '/model.ply'});
app.assets.add(asset);
await new Promise((resolve, reject) => {
    asset.ready(resolve);
    asset.on('error', reject);
    app.assets.load(asset);
});
const pivot = new pc.Entity('normalized-root');
const object = new pc.Entity('splat');
// Pin the per-instance path: its sort-completion event is observable.
object.addComponent('gsplat', {asset, unified: false});
const lower = spec.bounds[0], upper = spec.bounds[1];
const center = lower.map((v, i) => (v + upper[i]) / 2);
const radius = Math.hypot(...lower.map((v, i) => (upper[i] - v) / 2));
object.setLocalPosition(...center.map(v => -v));
pivot.setLocalScale(1 / radius, 1 / radius, 1 / radius);
pivot.setLocalEulerAngles(0, 0, spec.rotation_z);
pivot.addChild(object);
app.root.addChild(pivot);
const gl = device.gl;
const debugRenderer = gl.getExtension('WEBGL_debug_renderer_info');
window.graphicsInfo = {
    vendor: debugRenderer ? gl.getParameter(debugRenderer.UNMASKED_VENDOR_WEBGL) : 'unavailable',
    renderer: debugRenderer ? gl.getParameter(debugRenderer.UNMASKED_RENDERER_WEBGL) : 'unavailable'
};
let hasSorted = false;
window.renderFrame = async (view) => {
    const yaw = view.yaw * Math.PI / 180, pitch = view.pitch * Math.PI / 180;
    const target = new pc.Vec3(view.pan_x, view.pan_y, 0);
    camera.setPosition(target.x + view.distance * Math.cos(pitch) * Math.sin(yaw),
        target.y + view.distance * Math.sin(pitch),
        target.z + view.distance * Math.cos(pitch) * Math.cos(yaw));
    camera.lookAt(target);
    const b = view.background === 'light' ? 0.92 : 0.025;
    camera.camera.clearColor = new pc.Color(b, b, b, 1);
    const instance = object.gsplat.instance;
    if (!instance?.sorter) throw Error('Pinned renderer requires a CPU-sortable GSplat instance');
    // Check the same object-space camera values used by the pinned engine.
    const cameraMatrix = camera.getWorldTransform();
    const inverseModel = new pc.Mat4().invert(instance.meshInstance.node.getWorldTransform());
    const position = inverseModel.transformPoint(cameraMatrix.getTranslation(new pc.Vec3()));
    const direction = inverseModel.transformVector(cameraMatrix.getZ(new pc.Vec3()));
    const changed = !position.equalsApprox(instance.lastCameraPosition) ||
        !direction.equalsApprox(instance.lastCameraDirection);
    if (changed || !hasSorted) {
        await new Promise((resolve, reject) => {
            const done = () => {clearTimeout(timer); resolve();};
            const timer = setTimeout(() => {
                instance.sorter.off('updated', done);
                reject(Error('Gaussian sorting timed out'));
            }, spec.timeout * 1000);
            instance.sorter.once('updated', done);
            instance.sort(camera);
        });
        hasSorted = true;
    }
    // Apply the completed order before drawing, even on the first frame.
    instance.update();
    await new Promise(resolve => {
        app.once('postrender', resolve);
        app.renderNextFrame = true;
    });
    // Let Chromium present the already-rendered canvas, without extra scene draws.
    for (let i = 0; i < 2; i++) await new Promise(r => requestAnimationFrame(r));
};
window.ready = true;
