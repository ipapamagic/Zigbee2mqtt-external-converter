import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import {Zcl} from 'zigbee-herdsman';
import {addExternalDefinition, findByDevice, removeExternalDefinitions} from 'zigbee-herdsman-converters';
import {access as ea} from 'zigbee-herdsman-converters/lib/exposes';
import source from '../external_converters/aqara-airer-h1.mjs';

const NAME = 'aqara-airer-h1.mjs';

// 上游以 constructor 名稱判斷 entity 種類，所以 class 必須叫 Endpoint。
class Endpoint {
    ID = 1;
    deviceIeeeAddress = '0x0000000000000000';
    // cluster 清單與屬性值取自 RESEARCH.md 第 4 節
    inputClusters = [1030, 5, 4, 3, 0, 768, 8, 6, 64704];
    outputClusters = [25, 10];
    supportsInputCluster(key) {
        return this.inputClusters.includes(typeof key === 'number' ? key : Zcl.Clusters[key]?.ID);
    }
    supportsOutputCluster(key) {
        return this.outputClusters.includes(typeof key === 'number' ? key : Zcl.Clusters[key]?.ID);
    }
    getInputClusters() {
        return this.inputClusters.map((id) => Zcl.Utils.getCluster(id, 4447, {}));
    }
    getOutputClusters() {
        return this.outputClusters.map((id) => Zcl.Utils.getCluster(id, 4447, {}));
    }
    getClusterAttributeValue(cluster, attribute) {
        return {colorCapabilities: 16, colorTempPhysicalMin: 153, colorTempPhysicalMax: 370}[attribute];
    }
    saveClusterAttributeKeyValue() {}
}

/** 任何會送出訊息的呼叫都記錄下來。 */
function mockDevice() {
    const calls = [];
    const record = (method) => async (...args) => void calls.push([method, ...args]);
    const endpoint = new Endpoint();
    endpoint.getDevice = () => device;
    for (const method of ['read', 'write', 'command', 'commandResponse', 'zclCommand', 'bind', 'configureReporting']) endpoint[method] = record(method);
    const device = {
        modelID: 'lumi.airer.acn001',
        manufacturerName: 'Aqara',
        manufacturerID: 4447,
        type: 'Router',
        ieeeAddr: '0x0000000000000000',
        meta: {},
        powerSource: 'DC Source',
        save() {},
        customClusters: {},
        endpoints: [endpoint],
        getEndpoint: () => endpoint,
        addCustomCluster(name, cluster) {
            this.customClusters[name] = cluster;
        },
    };
    return {device, endpoint, calls};
}

async function load(device) {
    removeExternalDefinitions(NAME);
    source.externalConverterName = NAME;
    addExternalDefinition(source);
    return await findByDevice(device, false);
}

function convert(definition, cluster, data) {
    return Object.assign(
        {},
        ...definition.fromZigbee
            .filter((c) => c.cluster === cluster && c.type.includes('attributeReport'))
            .map((c) => c.convert(definition, {data, type: 'attributeReport', endpoint: new Endpoint()}, () => {}, {}, {state: {}})),
    );
}

test('通過上游驗證並配對型號', async () => {
    const definition = await load(mockDevice().device);
    assert.equal(definition.model, 'ZNLYJ13LM');
    assert.equal(definition.vendor, 'Aqara');
});

for (const cluster of ['manuSpecificLumi', '64704']) {
    test(`解讀馬達狀態與原始位置（cluster ${cluster}）`, async () => {
        const definition = await load(mockDevice().device);
        assert.deepEqual(convert(definition, cluster, {679: 1}), {motor_state_airer: 'up'});
        assert.deepEqual(convert(definition, cluster, {679: 0, 680: 22}), {motor_state_airer: 'stopped', position_airer: 78, state_airer: 'OPEN'});
        assert.deepEqual(convert(definition, cluster, {679: 2}), {motor_state_airer: 'down'});
        assert.deepEqual(convert(definition, cluster, {679: 0, 680: 33}), {motor_state_airer: 'stopped', position_airer: 67, state_airer: 'OPEN'});
        assert.deepEqual(convert(definition, cluster, {680: 0}), {position_airer: 100, state_airer: 'OPEN'});
        assert.deepEqual(convert(definition, cluster, {679: 9}), {motor_state_airer: 'unknown'});
        assert.deepEqual(convert(definition, cluster, {247: Buffer.from([1])}), {});
    });
}

test('解讀標準燈光與運轉狀態回報', async () => {
    const definition = await load(mockDevice().device);
    assert.equal(convert(definition, 'genOnOff', {onOff: 1}).state, 'ON');
    assert.equal(convert(definition, 'genOnOff', {onOff: 0}).state, 'OFF');
    assert.equal(convert(definition, 'genLevelCtrl', {currentLevel: 254}).brightness, 254);
    assert.equal(convert(definition, 'lightingColorCtrl', {colorTemperature: 153}).color_temp, 153);
    assert.deepEqual(convert(definition, 'msOccupancySensing', {occupancy: 1}), {occupancy: true});
    assert.deepEqual(convert(definition, 'msOccupancySensing', {occupancy: 0}), {occupancy: false});
});

test('保留 Z2M 自動產生定義的全部功能，只新增晾衣機欄位', async () => {
    const {device} = mockDevice();
    removeExternalDefinitions(NAME);
    const original = await findByDevice(device, true);
    const definition = await load(device);
    const describe = (x) => JSON.stringify([x.type, x.property, x.access, x.values, (x.features ?? []).map((f) => [f.name, f.access, f.value_min, f.value_max])]);
    const before = original.exposes.map(describe);
    const after = definition.exposes.map(describe);

    assert.equal(original.generated, true);
    assert.equal(before.length, 5); // occupancy、identify、light、effect、power_on_behavior
    for (const item of before) assert.ok(after.includes(item), `少了 ${item}`);
    const added = definition.exposes.filter((x) => !before.includes(describe(x)));
    const cover = added.find((x) => x.type === 'cover');
    assert.deepEqual(cover.features.map((f) => [f.property, f.access]), [['state_airer', ea.ALL], ['position_airer', ea.ALL]]);
    const status = added.filter((x) => x !== cover);
    assert.deepEqual(status.map((x) => x.property).sort(), ['air_drying', 'disinfection', 'heat_drying', 'motor_state_airer']);
    const writable = status.filter((x) => x.access & ea.SET).map((x) => x.property);
    assert.deepEqual(writable.sort(), ['air_drying', 'disinfection', 'heat_drying'], '馬達狀態不可寫');

    const keys = (d) => d.toZigbee.flatMap((c) => c.key).sort();
    const own = definition.toZigbee.filter((c) => c.endpoints?.includes('airer') || ['motor_state', 'air_drying', 'heat_drying', 'disinfection'].includes(c.key[0]));
    assert.deepEqual(own.filter((c) => c.convertSet).map((c) => c.key), [['state'], ['position'], ['air_drying'], ['heat_drying'], ['disinfection']]);
    // 群組專用的燈光 converter 與原有的完全相同，只多了 endpoints
    const [groupLight, ...rest] = definition.toZigbee.filter((c) => c.endpoints?.includes('group_only'));
    assert.equal(rest.length, 0);
    const {endpoints, ...groupLightWithoutEndpoints} = groupLight;
    assert.deepEqual(groupLightWithoutEndpoints, original.toZigbee.find((c) => c.key.includes('state')));
    assert.ok(definition.toZigbee.includes(original.toZigbee.find((c) => c.key.includes('state'))), '單一設備仍使用原有的燈光 converter');
    assert.deepEqual(keys(definition), [...keys(original), ...groupLight.key, ...own.flatMap((c) => c.key)].sort());
    assert.deepEqual(definition.options.map((o) => o.name).sort(), original.options.map((o) => o.name).sort());
    assert.deepEqual(definition.ota, original.ota);
});

test('IPa 2026-12-23 實機 log 的原始 frame', async () => {
    const definition = await load(mockDevice().device);
    // 取自 zh:zstack 的 AF incomingMsg data，未改動
    const cases = [
        [[28, 95, 17, 24, 10, 167, 2, 32, 1, 245, 0, 35, 0, 201, 130, 31], {motor_state_airer: 'up'}],
        [[28, 95, 17, 38, 10, 167, 2, 32, 2, 245, 0, 35, 0, 201, 130, 31], {motor_state_airer: 'down'}],
        [[28, 95, 17, 43, 10, 167, 2, 32, 0, 168, 2, 32, 100, 245, 0, 35, 0, 201, 130, 31], {motor_state_airer: 'stopped', position_airer: 0, state_airer: 'CLOSE'}],
        [[28, 95, 17, 47, 10, 167, 2, 32, 0, 168, 2, 32, 91, 245, 0, 35, 0, 201, 130, 31], {motor_state_airer: 'stopped', position_airer: 9, state_airer: 'OPEN'}],
        [[28, 95, 17, 52, 10, 176, 2, 32, 1, 245, 0, 35, 0, 201, 130, 31], {air_drying: true}],
        [[28, 95, 17, 54, 10, 176, 2, 32, 0, 245, 0, 35, 0, 201, 130, 31], {air_drying: false}],
        [[28, 95, 17, 56, 10, 177, 2, 32, 1, 245, 0, 35, 0, 201, 130, 31], {heat_drying: true}],
        [[28, 95, 17, 62, 10, 177, 2, 32, 0, 245, 0, 35, 0, 201, 130, 31], {heat_drying: false}],
        [[28, 95, 17, 64, 10, 178, 2, 32, 1, 245, 0, 35, 0, 201, 130, 31], {disinfection: true}],
        [[28, 95, 17, 66, 10, 178, 2, 32, 0, 245, 0, 35, 0, 201, 130, 0], {disinfection: false}],
    ];
    for (const [bytes, expected] of cases) {
        const buffer = Buffer.from(bytes);
        const frame = Zcl.Frame.fromBuffer(64704, Zcl.Header.fromBuffer(buffer), buffer, {});
        const data = Object.fromEntries(frame.payload.map((x) => [x.attrId, x.attrData]));
        assert.deepEqual(convert(definition, frame.cluster.name, data), expected);
    }
});

test('主動讀取：只送出 read，並能解讀實機回應', async () => {
    const {device, endpoint, calls} = mockDevice();
    const definition = await load(device);
    for (const key of ['motor_state', 'air_drying', 'heat_drying', 'disinfection']) {
        await definition.toZigbee.find((c) => c.key.includes(key)).convertGet(endpoint, key, {});
    }
    assert.deepEqual(
        calls,
        [679, 688, 689, 690].map((id) => ['read', 0xfcc0, [id], {manufacturerCode: 4447}]),
    );
    // IPa 2026-12-23 23:20 於最高點讀取的原始回應
    const buffer = Buffer.from([28, 95, 17, 34, 1, 167, 2, 0, 32, 0, 168, 2, 0, 32, 0, 176, 2, 0, 32, 0, 177, 2, 0, 32, 0, 178, 2, 0, 32, 0]);
    const frame = Zcl.Frame.fromBuffer(64704, Zcl.Header.fromBuffer(buffer), buffer, {});
    const data = Object.fromEntries(frame.payload.map((x) => [x.attrId, x.attrData]));
    const expected = {motor_state_airer: 'stopped', position_airer: 100, state_airer: 'OPEN', air_drying: false, heat_drying: false, disinfection: false};
    assert.deepEqual(convert(definition, frame.cluster.name, data), expected);
});

test('升降停：寫入內容與 IPa 實機測試的指令完全相同', async () => {
    const {device, endpoint, calls} = mockDevice();
    const definition = await load(device);
    const airer = definition.toZigbee.find((c) => c.key.includes('state') && c.endpoints?.includes('airer'));
    for (const value of ['OPEN', 'close', 'STOP']) assert.equal(await airer.convertSet(endpoint, 'state', value, {}), undefined);
    assert.deepEqual(
        calls,
        [1, 2, 0].map((value) => ['write', 0xfcc0, {679: {value, type: 32}}, {manufacturerCode: 4447}]),
    );
    calls.length = 0;
    for (const value of ['ON', 'OFF', '', 1, null, 'constructor', {}]) await assert.rejects(() => airer.convertSet(endpoint, 'state', value, {}), /Invalid airer/);
    assert.deepEqual(calls, []);
});

test('定位：100 = 最高（設備 0）、0 = 最低（設備 100），不接受無效值', async () => {
    const {device, endpoint, calls} = mockDevice();
    const definition = await load(device);
    const position = definition.toZigbee.find((c) => c.key.includes('position'));
    for (const value of [90, 100, 0, 49.6]) assert.equal(await position.convertSet(endpoint, 'position', value, {}), undefined);
    assert.deepEqual(
        calls,
        // 第一筆與 IPa 實機測試的 680 = 10 相同
        [10, 0, 100, 50].map((value) => ['write', 0xfcc0, {680: {value, type: 32}}, {manufacturerCode: 4447}]),
    );
    calls.length = 0;
    for (const value of [-1, 101, NaN, Infinity, null, undefined, '', '50', true, [], {}]) {
        await assert.rejects(() => position.convertSet(endpoint, 'position', value, {}), /Invalid airer position/);
    }
    assert.deepEqual(calls, []);
});

test('風乾、烘乾、消毒：寫入內容與 IPa 實機測試相同', async () => {
    const {device, endpoint, calls} = mockDevice();
    const definition = await load(device);
    const find = (key) => definition.toZigbee.find((c) => c.key.includes(key));
    for (const key of ['air_drying', 'heat_drying', 'disinfection']) {
        for (const value of [true, false]) await find(key).convertSet(endpoint, key, value, {});
        for (const value of ['ON', 'true', 1, 0, null, undefined]) await assert.rejects(() => find(key).convertSet(endpoint, key, value, {}), /Invalid/);
    }
    assert.deepEqual(
        calls,
        [[688, 1], [688, 0], [689, 1], [689, 0], [690, 1], [690, 0]].map(([id, value]) => ['write', 0xfcc0, {[id]: {value, type: 32}}, {manufacturerCode: 4447}]),
    );
});

test('傳送失敗時只有停止、風乾關、消毒關會重送一次；烘乾關不重送，避免略過散熱', async () => {
    const definition = await load(mockDevice().device);
    const find = (key) => definition.toZigbee.find((c) => c.key.includes(key) && (key !== 'state' || c.endpoints?.includes('airer')));
    const cases = [['state', 'OPEN', 1], ['state', 'CLOSE', 1], ['state', 'STOP', 2], ['position', 50, 1], ['air_drying', true, 1], ['air_drying', false, 2]];
    for (const [key, value, expected] of [...cases, ['heat_drying', true, 1], ['heat_drying', false, 1], ['disinfection', true, 1], ['disinfection', false, 2]]) {
        let attempts = 0;
        const failing = new Endpoint();
        failing.write = async () => (attempts++, Promise.reject(new Error('timeout')));
        await assert.rejects(() => find(key).convertSet(failing, key, value, {}), /timeout/);
        assert.equal(attempts, expected, `${key} ${value}`);
    }
});

test('HA 不把 occupancy 當成人體感應', async () => {
    const definition = await load(mockDevice().device);
    const payload = {device_class: 'occupancy'};
    definition.meta.overrideHaDiscoveryPayload(payload);
    assert.equal(payload.device_class, 'running');
});

test('燈光的 state 收到 OPEN/CLOSE/STOP 不會送出任何訊息', async () => {
    const {device, endpoint, calls} = mockDevice();
    const definition = await load(device);
    const converter = definition.toZigbee.find((c) => c.key.includes('state') && !c.endpoints);
    for (const value of ['OPEN', 'CLOSE', 'STOP']) {
        const meta = {message: {state: value}, mapped: definition, options: {}, state: {}, device};
        await assert.rejects(async () => await converter.convertSet(endpoint, 'state', value, meta), /state|valid|value/i);
    }
    assert.deepEqual(calls, []);
});

test('燈光開關、亮度、色溫送出標準 command', async () => {
    const {device, endpoint, calls} = mockDevice();
    const definition = await load(device);
    for (const [key, value] of [
        ['state', 'ON'],
        ['state', 'OFF'],
        ['brightness', 100],
        ['color_temp', 200],
    ]) {
        const converter = definition.toZigbee.find((c) => c.key.includes(key) && c.convertSet && !c.endpoints);
        const meta = {message: {[key]: value}, mapped: definition, options: {}, state: {}, device};
        await converter.convertSet(endpoint, key, value, meta);
    }
    const sent = calls.filter(([method]) => method === 'command').map(([, cluster, command]) => `${cluster}.${command}`);
    assert.deepEqual(sent, ['genOnOff.on', 'genOnOff.off', 'genLevelCtrl.moveToLevelWithOnOff', 'lightingColorCtrl.moveToColorTemp']);
    assert.ok(calls.every(([, cluster]) => ['genOnOff', 'genLevelCtrl', 'lightingColorCtrl'].includes(cluster)));
});

test('configure 不寫入屬性、不送 command，也不碰 0xFCC0', async () => {
    const {device, endpoint, calls} = mockDevice();
    const definition = await load(device);
    await definition.configure(device, endpoint, definition);
    assert.equal(device.customClusters.manuSpecificLumi.ID, 0xfcc0);
    const nonRead = calls.filter(([method]) => method !== 'read').map(([method, cluster]) => [method, cluster]);
    assert.deepEqual(nonRead, [
        ['bind', 'msOccupancySensing'],
        ['configureReporting', 'msOccupancySensing'],
    ]);
    assert.ok(!calls.some(([, cluster]) => ['manuSpecificLumi', '64704', 0xfcc0].includes(cluster)));
});

test('未註冊 0xFCC0 時，herdsman 實際給的 cluster 名稱也有對應 converter', async () => {
    const definition = await load(mockDevice().device);
    // ZCL report：manufacturer 0x115F、屬性 0x02A7、UINT8、值 1（型別為測試假設，不影響名稱判斷）
    const buffer = Buffer.from([0x1c, 0x5f, 0x11, 1, 0x0a, 0xa7, 0x02, 0x20, 1]);
    const frame = Zcl.Frame.fromBuffer(0xfcc0, Zcl.Header.fromBuffer(buffer), buffer, {});
    assert.deepEqual(convert(definition, frame.cluster.name, {[frame.payload[0].attrId]: frame.payload[0].attrData}), {motor_state_airer: 'up'});
});

test('實機用過的查詢與 CAPTURE.md 的讀取編碼為唯讀 ZCL 查詢', () => {
    const cluster = {ID: 0xfcc0, name: 'manuSpecificLumi', attributes: {}, commands: {}, commandsResponse: {}};
    const encode = (name, payload) => {
        const command = Zcl.Utils.getGlobalCommand(name);
        const {GLOBAL} = Zcl.FrameType;
        return Zcl.Frame.create(GLOBAL, Zcl.Direction.CLIENT_TO_SERVER, true, 4447, 1, command, cluster, payload, {}, 0).toBuffer().toString('hex');
    };
    // 0x15 = Discover Attributes Extended，起點 0x02A0，最多 16 個
    assert.equal(encode('discoverExt', {startAttrId: 672, maxAttrIds: 16}), '145f110115a00210');
    // 0x00 = Read Attributes
    assert.equal(encode('read', [679, 680, 688, 689, 690].map((attrId) => ({attrId}))), '145f110100a702a802b002b102b202');
});

test('行程設定未驗證：只有五個已實測的 0xFCC0 屬性可寫，校正相關輸入都不處理', async () => {
    const {device, endpoint, calls} = mockDevice();
    const definition = await load(device);
    const keys = definition.toZigbee.flatMap((c) => c.key ?? []);
    for (const key of ['limits_calibration', 'automatic_calibration', 'upper_limit', 'lower_limit', 'calibration']) {
        assert.ok(!keys.includes(key), key);
    }

    // 對每個會寫入 0xFCC0 的 converter 送出所有合法值，收集實際寫入的屬性
    const airer = (key) => definition.toZigbee.find((c) => c.key.includes(key) && (key !== 'state' || c.endpoints?.includes('airer')));
    for (const value of ['OPEN', 'CLOSE', 'STOP']) await airer('state').convertSet(endpoint, 'state', value, {});
    for (let value = 0; value <= 100; value++) await airer('position').convertSet(endpoint, 'position', value, {});
    for (const key of ['air_drying', 'heat_drying', 'disinfection']) {
        for (const value of [true, false]) await airer(key).convertSet(endpoint, key, value, {});
    }
    const written = new Set(calls.flatMap(([method, , payload]) => (method === 'write' ? Object.keys(payload).map(Number) : [])));
    assert.deepEqual([...written].sort(), [679, 680, 688, 689, 690]);

    // 窗簾型號的校正字串不得被當成升降指令
    calls.length = 0;
    for (const value of ['start', 'end', 'reset', 'recalibrate']) await assert.rejects(() => airer('state').convertSet(endpoint, 'state', value, {}), /Invalid airer/);
    assert.deepEqual(calls, []);
});

test('候選的行程屬性用途不明，不輸出任何欄位', async () => {
    const definition = await load(mockDevice().device);
    assert.deepEqual(convert(definition, 'manuSpecificLumi', {674: true, 681: 1, 682: 1, 683: 1, 685: 1, 686: Buffer.from([1]), 694: 1, 695: 0}), {});
});

test('群組與未知種類的對象：晾衣機功能全部拒絕，讀取也不送出', async () => {
    const definition = await load(mockDevice().device);
    class Group {
        members = [];
    }
    for (const entity of [new Group(), {}]) {
        const sent = [];
        for (const method of ['read', 'write', 'command']) entity[method] = async (...args) => void sent.push([method, ...args]);
        for (const [key, value] of [['state', 'OPEN'], ['state', 'STOP'], ['position', 50], ['air_drying', true], ['heat_drying', false], ['disinfection', true], ['motor_state']]) {
            const converter = definition.toZigbee.find((c) => c.key.includes(key) && (key !== 'state' || c.endpoints?.includes('airer')));
            if (converter.convertSet) await assert.rejects(() => converter.convertSet(entity, key, value, {}), /not supported in groups/);
            await assert.rejects(() => converter.convertGet(entity, key, {}), /not supported in groups/);
        }
        assert.deepEqual(sent, []);
    }
});

test('CAPTURE.md 給使用者的指令只有讀取，且不含識別資訊', () => {
    const text = readFileSync(new URL('../CAPTURE.md', import.meta.url), 'utf8');
    const payloads = [...text.matchAll(/payload: '(.+)'$/gm), ...text.matchAll(/```json\n([\s\S]+?)```/g)].map((x) => JSON.parse(x[1]));
    assert.equal(payloads.length, 2);
    // 行程設定的快照要包含所有候選屬性；674 用途未知，只讀不寫
    assert.deepEqual(payloads[0].read.attributes, [674, 679, 680, 681, 682, 683, 685, 686, 694, 695]);
    for (const payload of payloads) {
        assert.deepEqual(Object.keys(payload), ['read']);
        assert.equal(payload.read.cluster, 0xfcc0);
        assert.deepEqual(payload.read.options, {manufacturerCode: 4447});
        // 254 = 序號，672／673 可能含遙控器識別碼
        for (const id of [254, 672, 673]) assert.ok(!payload.read.attributes.includes(id), String(id));
    }
});
