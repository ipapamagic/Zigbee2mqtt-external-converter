/**
 * 用真實 Zigbee2MQTT 的 converter 載入器與 Home Assistant discovery 檢查 converter。
 * Zigbee 與 MQTT 都是模擬的，不會連線。
 *
 * 用法：Z2M_DIR=<已編譯的 zigbee2mqtt> TEST_DIR=<可寫入的空目錄> npm run test:integration
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const {Z2M_DIR, TEST_DIR} = process.env;
assert.ok(Z2M_DIR && TEST_DIR, '請設定 Z2M_DIR 與 TEST_DIR');
const FILE = 'aqara-airer-h1.mjs';
const dir = path.join(TEST_DIR, 'external_converters');
fs.mkdirSync(dir, {recursive: true});
fs.copyFileSync(path.join(__dirname, '../../external_converters', FILE), path.join(dir, FILE));
fs.writeFileSync(
    path.join(TEST_DIR, 'configuration.yaml'),
    'version: 5\nmqtt:\n  server: mqtt://localhost:1\nserial: {}\nadvanced:\n  log_output: [console]\n  enable_external_js: true\n',
);
process.env.ZIGBEE2MQTT_DATA = TEST_DIR;

const load = (name) => require(path.join(path.resolve(Z2M_DIR), 'dist', name)).default;
require(path.join(path.resolve(Z2M_DIR), 'dist/util/settings')).reRead();
load('util/logger').init();
const Device = load('model/device');
const ExternalConverters = load('extension/externalConverters');
const HomeAssistant = load('extension/homeassistant');

const {Zcl} = require(require.resolve('zigbee-herdsman', {paths: [path.resolve(Z2M_DIR)]}));
const inputClusters = [1030, 5, 4, 3, 0, 768, 8, 6, 64704];
const endpoint = {
    ID: 1,
    inputClusters,
    outputClusters: [25, 10],
    getDevice: () => device.zh,
    saveClusterAttributeKeyValue: () => {},
    read: async () => ({}),
    supportsInputCluster: (key) => inputClusters.includes(typeof key === 'number' ? key : Zcl.Clusters[key]?.ID),
    supportsOutputCluster: () => false,
    getInputClusters: () => inputClusters.map((id) => Zcl.Utils.getCluster(id, 4447, {})),
    getOutputClusters: () => [],
    deviceIeeeAddress: '0x0000000000000000',
    constructor: {name: 'Endpoint'},
    getClusterAttributeValue: (cluster, attribute) => ({colorCapabilities: 16, colorTempPhysicalMin: 153, colorTempPhysicalMax: 370})[attribute],
};
const device = new Device({
    modelID: 'lumi.airer.acn001',
    manufacturerName: 'Aqara',
    type: 'Router',
    ieeeAddr: '0x0000000000000000',
    interviewState: 'SUCCESSFUL',
    meta: {},
    manufacturerID: 4447,
    endpoints: [endpoint],
    customClusters: {},
    getEndpoint: () => endpoint,
});
const zigbee = {resolveDevicesDefinitions: async (ignoreCache) => await device.resolveDefinition(ignoreCache)};
const mqtt = {publish: async () => {}};
const eventBus = {onMQTTMessage() {}, emitDevicesChanged() {}, removeListeners() {}};
const noop = async () => {};

const discover = () => {
    const ha = Object.create(HomeAssistant.prototype);
    const exposes = device.exposes();
    return exposes.flatMap((expose) => ha.exposeToConfig([expose], device, exposes));
};
const CONTROL_TYPES = ['cover', 'button', 'switch', 'select', 'number', 'text'];

/**
 * 群組：Publish、Groups、HA discovery、definition 與 herdsman 的 Group 都是真實程式，
 * 只在 adapter 層攔截，所以比對的是實際會廣播出去的 ZCL frame。
 */
async function testGroups(publish, names) {
    const herdsmanModel = (name) => require(path.join(path.resolve(Z2M_DIR), 'node_modules/zigbee-herdsman/dist/controller/model', name)).default;
    const Group = load('model/group');
    const Groups = load('extension/groups');
    const logger = load('util/logger');
    let frames = [];
    herdsmanModel('entity').injectAdapter({sendZclFrameToGroup: async (id, frame) => void frames.push(frame)});

    // 其他成員使用 Z2M 內建的真實定義
    const member = async (modelID, ieeeAddr, clusters) => {
        const ep = {
            ...endpoint,
            inputClusters: clusters,
            deviceIeeeAddress: ieeeAddr,
            getDevice: () => result.zh,
            supportsInputCluster: (key) => clusters.includes(typeof key === 'number' ? key : Zcl.Clusters[key]?.ID),
        };
        const zh = {modelID, ieeeAddr, type: 'Router', interviewState: 'SUCCESSFUL', meta: {}, manufacturerID: 4447, endpoints: [ep], customClusters: {}, getEndpoint: () => ep};
        const result = new Device(zh);
        await result.resolveDefinition();
        assert.ok(result.definition && !result.definition.generated, modelID);
        return result;
    };
    const lamp = await member('lumi.light.aqcn02', '0x0000000000000001', [0, 3, 4, 5, 6, 8, 768]);
    const curtain = await member('lumi.curtain.acn002', '0x0000000000000002', [0, 3, 4, 5, 13, 19, 64704]);
    const stdCurtain = await member('lumi.curtain.acn011', '0x0000000000000003', [0, 3, 4, 5, 258, 64704]);
    const all = [device, lamp, curtain, stdCurtain];
    const resolveDevice = (id) => all.find((d) => d.ieeeAddr === id);
    const makeGroup = (...members) => new Group(new (herdsmanModel('group'))(1, 9, members.map((d) => d.zh.endpoints[0]), {}), resolveDevice);
    let group;
    names.resolveEntity = (id) => (id === 'airer-h1' ? device : id === 'g' ? group : resolveDevice(id?.ieeeAddr ?? id));

    const errors = [];
    const originalError = logger.error;
    logger.error = (message) => void errors.push(String(message));
    const send = async (message, topic = 'g/set') => {
        frames = [];
        errors.length = 0;
        await publish.onMQTTMessage({topic: `zigbee2mqtt/${topic}`, message: typeof message === 'string' ? message : JSON.stringify(message)});
        return frames.map((f) => `${f.cluster.name}.${f.command.name}`);
    };
    const isPrivate = () => frames.some((f) => f.cluster.ID === 0xfcc0);

    // 成員只有晾衣機、或與燈混用（兩種順序）：燈光都正常
    for (const members of [[device], [device, device], [device, lamp], [lamp, device]]) {
        group = makeGroup(...members);
        assert.deepEqual(await send({state: 'ON'}), ['genOnOff.on']);
        assert.deepEqual(await send({state: 'OFF'}), ['genOnOff.off']);
        assert.deepEqual(await send('ON'), ['genOnOff.on']);
        assert.deepEqual(await send('OFF', 'g/set/state'), ['genOnOff.off']);
        assert.deepEqual(await send({state: 'TOGGLE'}), ['genOnOff.toggle']);
        // 同一則訊息只送一次，沒有因為多一個燈光 converter 而重複
        assert.deepEqual(await send({state: 'ON', brightness: 100}), ['genLevelCtrl.moveToLevelWithOnOff']);
        assert.deepEqual(await send({color_temp: 200}), ['lightingColorCtrl.moveToColorTemp']);
        assert.deepEqual(errors, []);
        assert.deepEqual(await send({state: ''}, 'g/get'), ['genOnOff.read']);
    }

    // 晾衣機功能：任何寫法都不送出
    const attempts = [
        ...['OPEN', 'CLOSE', 'STOP', 'open', 'stop'].flatMap((value) => [[value], [{state: value}], [value, 'g/set/state'], [{state: value, brightness: 100}], [{state_airer: value}], [{state: value, position: 0}]]),
        ...[0, 50, 100].flatMap((value) => [[{position: value}], [String(value), 'g/set/position'], [{position_airer: value}]]),
        ...['air_drying', 'heat_drying', 'disinfection'].flatMap((key) => [true, false].map((value) => [{[key]: value}])),
        [{motor_state: 'up'}],
        [{motor_state_airer: 'up'}],
        ...['motor_state', 'position', 'air_drying', 'heat_drying', 'disinfection'].map((key) => [{[key]: ''}, 'g/get']),
    ];
    for (const members of [[device], [device, lamp], [lamp, device]]) {
        group = makeGroup(...members);
        for (const args of attempts) {
            assert.deepEqual(await send(...args), [], JSON.stringify(args));
            assert.ok(errors.length > 0, `${JSON.stringify(args)} 應留下錯誤 log`);
        }
        // 燈光與被拒絕的欄位放在同一則訊息：燈光照常
        assert.deepEqual(await send({state: 'ON', position: 50}), ['genOnOff.on']);
    }
    // 群組沒有 endpoint，不能用 <群組>/airer/set 繞過
    assert.deepEqual(await send('OPEN', 'g/airer/set'), []);

    // effect 等原有燈光功能只送標準 cluster
    group = makeGroup(device);
    for (const value of ['blink', 'breathe', 'okay', 'channel_change', 'finish_effect', 'stop_effect']) {
        assert.deepEqual(await send({effect: value}), ['genIdentify.triggerEffect']);
    }
    assert.deepEqual(await send({effect: 'colorloop'}), ['lightingColorCtrl.moveHue']);
    assert.deepEqual(await send({effect: 'stop_colorloop'}), ['lightingColorCtrl.moveHue']);
    assert.deepEqual(await send({effect: 'STOP'}), []);
    for (const message of [{power_on_behavior: 'on'}, {identify: 'identify'}, {color_temp_startup: 200}, {brightness_move: 10}, {brightness_step: 10}]) {
        assert.equal((await send(message)).length, 1, JSON.stringify(message));
        assert.ok(!isPrivate(), JSON.stringify(message));
    }

    // 與窗簾混用：指令由排在前面的成員決定。無論順序，都不會寫入晾衣機的私有屬性
    for (const other of [curtain, stdCurtain]) {
        for (const members of [[device, other], [other, device]]) {
            group = makeGroup(...members);
            for (const message of [{state: 'OPEN'}, {state: 'CLOSE'}, {state: 'STOP'}, {position: 50}]) {
                const sent = await send(message);
                assert.ok(!isPrivate(), JSON.stringify(message));
                // 只有標準窗簾排在前面時會送出；acn002 的上游定義本身就不支援群組
                assert.equal(sent.length, members[0] === stdCurtain ? 1 : 0, `${members[0].zh.modelID} ${JSON.stringify(message)} ${sent}`);
            }
        }
    }
    group = makeGroup(device, curtain);
    assert.deepEqual(await send({state: 'ON'}), ['genOnOff.on']);
    group = makeGroup(curtain, device);
    assert.ok(!(await send({state: 'ON'})).includes('genOnOff.on'), 'README 記載的限制：窗簾排在前面時，群組燈光指令送不出去');

    // 狀態同步：群組開燈只更新燈光的 state，不得改到 state_airer
    group = makeGroup(device);
    names.groupsIterator = () => [group];
    const published = [];
    const groups = new Groups(names, mqtt, {exists: () => false, get: () => ({})}, async (entity, payload) => void published.push([entity.ID, payload]), eventBus, noop, noop, noop);
    await groups.onStateChange({entity: group, update: {state: 'ON', brightness: 100}, reason: undefined});
    assert.deepEqual(published, [[device.ID, {state: 'ON', brightness: 100}]]);
    // README 記載的限制：晾衣機移動後，群組顯示的 state 會變成 OPEN／CLOSE（只有顯示，沒有送出指令）
    published.length = 0;
    frames = [];
    await groups.onStateChange({entity: device, update: {state_airer: 'OPEN', position_airer: 50}, reason: undefined});
    assert.deepEqual(published, [[group.ID, {state: 'OPEN'}]]);
    assert.deepEqual(frames, []);

    // README 記載的限制：HA 會替群組產生 cover，但它的指令全部會被拒絕
    const ha = Object.create(HomeAssistant.prototype);
    ha.zigbee = names;
    assert.deepEqual(ha.getConfigs(group).map((x) => x.type).filter((x) => CONTROL_TYPES.concat('light').includes(x)).sort(), ['cover', 'light']);

    logger.error = originalError;
    console.log('群組測試通過');
}

/**
 * Position debounce with the real MQTT client class, event bus and Publish extension of Zigbee2MQTT and real timers.
 * Messages enter through Mqtt.onMessage, like messages from the broker, and nothing waits for the previous one.
 */
async function testDebounce(names) {
    const EventBus = load('eventBus');
    const Mqtt = load('mqtt');
    const Publish = load('extension/publish');
    const logger = load('util/logger');
    const bus = new EventBus();
    const client = new Mqtt(bus);
    const states = [];
    const publish = new Publish(names, client, {get: () => ({})}, async (entity, payload) => void states.push(payload), bus, noop, noop, noop);
    await publish.start();
    const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    const errors = [];
    const originalError = logger.error;
    logger.error = (message) => void errors.push(String(message));

    const originalWrite = endpoint.write;
    let writes = [];
    let start;
    let write = async () => {};
    endpoint.write = async (cluster, payload) => {
        const [[id, {value}]] = Object.entries(payload);
        writes.push({id: Number(id), value, at: Date.now() - start});
        await write(Number(id));
    };
    const begin = () => {
        writes = [];
        errors.length = 0;
        start = Date.now();
    };
    const send = (topic, payload) => client.onMessage(`zigbee2mqtt/${topic}`, Buffer.from(typeof payload === 'string' ? payload : JSON.stringify(payload)));
    const sent = () => writes.map(({id, value}) => [id, value]);

    // The case seen in use: 98, 68, 66 about one second apart
    begin();
    for (const position of [98, 68, 66]) {
        send('airer-h1/airer/set', {position});
        if (position !== 66) await sleep(1000);
    }
    await sleep(1500);
    assert.deepEqual(sent(), [[680, 34]]);
    assert.ok(writes[0].at >= 3150, `${writes[0].at} ms`);

    // Stop is not queued behind the waiting position, and the position is not sent afterwards
    for (const [topic, payload] of [['airer-h1/airer/set', 'STOP'], ['airer-h1/set', {state_airer: 'STOP'}], ['airer-h1/set/state_airer', 'STOP']]) {
        begin();
        send('airer-h1/set', {position_airer: 20});
        await sleep(100);
        send(topic, payload);
        await sleep(0);
        assert.deepEqual(sent(), [[679, 0]]);
        assert.ok(writes[0].at < 600, `${writes[0].at} ms`);
        await sleep(1300);
        assert.deepEqual(sent(), [[679, 0]]);
    }

    // The light and the other functions are not held up by a waiting position
    begin();
    send('airer-h1/airer/set', {position: 50});
    send('airer-h1/set', {heat_drying: false});
    await sleep(0);
    assert.deepEqual(sent(), [[689, 0]]);
    send('airer-h1/airer/set', 'OPEN');
    await sleep(1300);
    assert.deepEqual(sent(), [[689, 0], [679, 1]]);
    assert.deepEqual(errors, []);

    // Stop and position in one message, in both orders: only stop is sent, at once
    for (const message of [{position_airer: 20, state_airer: 'STOP'}, {state_airer: 'STOP', position_airer: 20}]) {
        begin();
        send('airer-h1/set', message);
        await sleep(50);
        assert.deepEqual(sent(), [[679, 0]], JSON.stringify(message));
        await sleep(1300);
        assert.deepEqual(sent(), [[679, 0]]);
        assert.equal(errors.length, 1);
    }

    // A failed write appears in the log and no state is published
    begin();
    write = async () => {
        throw new Error('no response');
    };
    send('airer-h1/airer/set', {position: 50});
    await sleep(1300);
    assert.deepEqual(sent(), [[680, 50]]);
    assert.match(errors.join(), /Publish 'set' 'position' to '.+' failed: 'Error: no response'/);
    assert.deepEqual(states, []);

    // Stop while the position is being sent: at once, and again after the position has ended
    write = (id) => (id === 680 ? sleep(500) : Promise.resolve());
    begin();
    send('airer-h1/airer/set', {position: 20});
    await sleep(1300);
    send('airer-h1/airer/set', 'STOP');
    await sleep(0);
    assert.deepEqual(sent(), [[680, 80], [679, 0]]);
    await sleep(700);
    assert.deepEqual(sent(), [[680, 80], [679, 0], [679, 0]]);
    assert.deepEqual(errors, []);

    endpoint.write = originalWrite;
    logger.error = originalError;
    bus.removeListeners(publish);
    console.log('Debounce tests passed');
}

// 上游的 sleep 不會讓程序保持執行。沒有這兩行，測試可能中途結束卻回報成功。
process.exitCode = 1;
setInterval(() => {}, 1000);

(async () => {
    // 先記下 Z2M 原本定義的控制實體
    await device.resolveDefinition();
    const originalControls = discover().filter((x) => CONTROL_TYPES.includes(x.type)).map((x) => x.object_id);

    const extension = new ExternalConverters(zigbee, mqtt, {}, noop, eventBus, noop, noop, noop);
    await extension.start();
    assert.ok(fs.existsSync(path.join(dir, FILE)), '檔案被改名為 .invalid');
    assert.equal(device.definition?.model, 'ZNLYJ13LM');
    assert.equal(device.definition.externalConverterName, FILE);

    const entries = discover();
    const found = Object.fromEntries(entries.map((x) => [x.object_id, x]));
    console.log(entries.map((x) => `${x.type}.${x.object_id}`).join('\n'));

    assert.equal(found.light?.type, 'light');
    assert.equal(found.motor_state_airer?.type, 'sensor');
    assert.equal(found.occupancy?.type, 'binary_sensor');
    // 原定義已有的控制實體之外，不得多出任何控制實體。
    const controls = entries.filter((x) => CONTROL_TYPES.includes(x.type)).map((x) => x.object_id);
    assert.deepEqual(controls.sort(), [...originalControls, 'cover_airer', 'switch_air_drying', 'switch_heat_drying', 'switch_disinfection'].sort());
    const payload = {...found.occupancy.discovery_payload};
    device.definition.meta.overrideHaDiscoveryPayload(payload);
    assert.equal(payload.device_class, 'running');
    // HA cover：可升降停、能顯示上升中／下降中，也有位置滑桿
    const cover = {...found.cover_airer.discovery_payload};
    device.definition.meta.overrideHaDiscoveryPayload(cover);
    assert.equal(cover.state_opening, 'up');
    assert.equal(cover.state_closing, 'down');
    assert.match(cover.value_template, /value_json\["motor_state"\]/);
    assert.equal(cover.set_position_topic, true);
    assert.equal(cover.position_topic, true);

    // 真實 Publish extension：HA 的 topic 與一般 topic 都要送到正確的 converter
    const Publish = load('extension/publish');
    let calls = [];
    for (const method of ['read', 'write', 'command']) endpoint[method] = async (...args) => void calls.push([method, ...args]);
    // 名稱解析用 Z2M 真正的程式，只有設備查找是模擬的
    const names = Object.create(load('zigbee').prototype);
    names.resolveEntity = (id) => (id === 'airer-h1' ? device : undefined);
    const publish = new Publish(names, mqtt, {get: () => ({})}, noop, eventBus, noop, noop, noop);
    await publish.start();
    const send = async (topic, message) => {
        calls = [];
        await publish.onMQTTMessage({topic: `zigbee2mqtt/${topic}`, message});
        return calls;
    };
    const write = (value) => [['write', 0xfcc0, {679: {value, type: 32}}, {manufacturerCode: 4447}]];
    for (const [value, id] of [['OPEN', 1], ['CLOSE', 2], ['STOP', 0]]) {
        assert.deepEqual(await send('airer-h1/airer/set', value), write(id));
        assert.deepEqual(await send('airer-h1/set', JSON.stringify({state_airer: value})), write(id));
        assert.deepEqual(await send('airer-h1/set', JSON.stringify({state: value})), [], '不得經由燈光的 state 控制馬達');
    }
    for (const [value, command] of [['ON', 'on'], ['OFF', 'off']]) {
        const sent = await send('airer-h1/set', JSON.stringify({state: value}));
        assert.deepEqual(sent.map((x) => x.slice(0, 3)), [['command', 'genOnOff', command]]);
    }
    // HA 滑桿送出的內容：套用 discovery 的 template
    const slider = cover.set_position_template.replace('{{ position }}', '90');
    assert.deepEqual(await send('airer-h1/airer/set', slider), [['write', 0xfcc0, {680: {value: 10, type: 32}}, {manufacturerCode: 4447}]]);
    assert.deepEqual(await send('airer-h1/set', JSON.stringify({position: 50})), [], '沒有後綴時不得定位');
    assert.deepEqual(await send('airer-h1/set', JSON.stringify({state_airer: 'OFF'})), []);

    // HA switch 送出的內容
    const set = (id, value) => ['write', 0xfcc0, {[id]: {value, type: 32}}, {manufacturerCode: 4447}];
    for (const [name, id] of [['air_drying', 688], ['heat_drying', 689], ['disinfection', 690]]) {
        const {payload_on, payload_off} = found[`switch_${name}`].discovery_payload;
        assert.deepEqual(await send(`airer-h1/set/${name}`, payload_on), [set(id, 1)]);
        assert.deepEqual(await send(`airer-h1/set/${name}`, payload_off), [set(id, 0)]);
    }
    assert.deepEqual(await send('airer-h1/set', JSON.stringify({air_drying: false, disinfection: false})), [set(688, 0), set(690, 0)]);
    await testDebounce(names);
    await testGroups(publish, names);
    await extension.stop();
    console.log('整合測試通過');
    process.exit(0);
})().catch((error) => {
    console.error(error);
    process.exit(1);
});
