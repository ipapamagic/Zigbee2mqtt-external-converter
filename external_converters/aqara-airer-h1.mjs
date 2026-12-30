/**
 * External converter for the Aqara Smart Clothes Drying Rack H1 (ZNLYJ13LM / lumi.airer.acn001).
 *
 * = the definition Zigbee2MQTT generates (light, occupancy, identify, OTA; all of it is kept)
 * + up, down, stop, position, air drying, heat drying and disinfection.
 * Not supported: setting the top and bottom limits over Zigbee. The remote control can do it, see the README.
 * The Zigbee write is unknown, do not guess it.
 * Every write to 0xFCC0 was tested on a real device: 679 = 0/1/2 (stop/up/down), 680 = 0-100 (position),
 * 688/689/690 = 0/1 (air drying/heat drying/disinfection off/on).
 * Position commands are debounced, see moveMotor. Stop is never delayed, see stopMotor.
 * In a Zigbee2MQTT group only standard functions such as the light work, the rack functions are refused
 * (see GROUP_LIGHT and deviceOnly).
 * Evidence and limitations: RESEARCH.md. Collecting more data: CAPTURE.md.
 */
import * as exposes from 'zigbee-herdsman-converters/lib/exposes';
import {lumiModernExtend} from 'zigbee-herdsman-converters/lib/lumi';
import * as m from 'zigbee-herdsman-converters/lib/modernExtend';
import * as globalStore from 'zigbee-herdsman-converters/lib/store';
import {isEndpoint} from 'zigbee-herdsman-converters/lib/utils';

const e = exposes.presets;
const ea = exposes.access;

const ATTR_MOTOR_STATE = 0x02a7; // 679
const ATTR_POSITION = 0x02a8; // 680

// Confirmed on a real device. Reports and writes use the same values.
const MOTOR_STATES = {0: 'stopped', 1: 'up', 2: 'down'};

// Confirmed on a real device: 1 = on, 0 = off.
const FUNCTIONS = {
    0x02b0: 'air_drying', // 688
    0x02b1: 'heat_drying', // 689
    0x02b2: 'disinfection', // 690
};

// Switching on and off over Zigbee is confirmed on a real device.
// After heat drying is turned off, the indicator flashes for a while before the device stops. A second off during that
// time stops it at once and may skip the cool-down, so this command is never repeated automatically.
const SWITCHES = {
    air_drying: {attribute: 0x02b0, retryOff: true},
    heat_drying: {attribute: 0x02b1, retryOff: false},
    disinfection: {attribute: 0x02b2, retryOff: true},
};

// Up = OPEN, down = CLOSE
const COVER_COMMANDS = {OPEN: 1, CLOSE: 2, STOP: 0};

// The cover properties get the suffix _airer to keep them apart from the `state` of the light. The device only has endpoint 1.
const AIRER = 'airer';

const CLUSTER = 0xfcc0;
const LUMI = {manufacturerCode: 0x115f};

// A slider sends several positions about one second apart while it is dragged. Only the last one is sent to the device.
const POSITION_DEBOUNCE_MS = 1200;
const MOTOR_STORE_KEY = 'aqara_airer_h1_motor';

const REPORT_TYPES = ['attributeReport', 'readResponse'];

function convertAirer(model, msg) {
    const result = {};
    const motor = msg.data[ATTR_MOTOR_STATE];
    const position = msg.data[ATTR_POSITION];
    // Report values not seen before as unknown, so that no outdated state stays visible.
    if (motor !== undefined) result[`motor_state_${AIRER}`] = MOTOR_STATES[motor] ?? 'unknown';
    if (position !== undefined) {
        // Device: 0 = top, 100 = bottom. Cover convention: 100 = fully open (top).
        result[`position_${AIRER}`] = 100 - position;
        result[`state_${AIRER}`] = position === 100 ? 'CLOSE' : 'OPEN';
    }
    for (const [id, name] of Object.entries(FUNCTIONS)) {
        if (msg.data[id] !== undefined) result[name] = msg.data[id] === 1;
    }
    return result;
}

const fromZigbee = [
    {cluster: 'manuSpecificLumi', type: REPORT_TYPES, convert: convertAirer},
    // While 0xFCC0 is not registered by name (e.g. loaded without a restart), herdsman uses the ID as cluster name.
    {cluster: '64704', type: REPORT_TYPES, convert: convertAirer},
];

/**
 * Writes one UINT8 attribute. `retry` is only for stop and off commands that are safe to repeat. Commands that start
 * something are not repeated, so that nothing starts unexpectedly after a delay.
 */
async function writeAttribute(entity, attribute, value, retry) {
    const write = () => entity.write(CLUSTER, {[attribute]: {value, type: 0x20}}, LUMI);
    try {
        await write();
    } catch (error) {
        if (!retry) throw error;
        await write();
    }
    // No optimistic state update, the device reports the new state.
}

/**
 * Motor commands of one device:
 * - pending: the move that has not been sent yet, at most one
 * - moves: the up, down and position writes that have been sent and not finished
 * - sent: counts the motor commands sent, to recognize a newer one
 * The store of zigbee-herdsman-converters outlives a reload of this file, so a stop also cancels a move of the old version.
 */
function getMotor(entity) {
    let motor = globalStore.getValue(entity, MOTOR_STORE_KEY);
    if (!motor) {
        motor = {pending: undefined, moves: new Set(), sent: 0};
        globalStore.putValue(entity, MOTOR_STORE_KEY, motor);
    }
    return motor;
}

/** Drops the move that has not been sent yet. Its convertSet ends without a state, because nothing was sent. */
function cancelPendingMove(motor) {
    const {pending} = motor;
    if (!pending) return;
    motor.pending = undefined;
    clearTimeout(pending.timer);
    pending.resume?.();
}

/**
 * Sends an up, down or position command, unless a newer motor command replaces it during `delay`.
 * While another move is still being sent, it waits for that one, so that an old target cannot arrive last and win.
 * A failed write is thrown to the caller, like for every other command.
 */
async function moveMotor(entity, attribute, value, delay = 0) {
    const motor = getMotor(entity);
    cancelPendingMove(motor);
    const pending = {};
    motor.pending = pending;
    if (delay > 0) {
        await new Promise((resolve) => {
            pending.resume = resolve;
            pending.timer = setTimeout(resolve, delay);
        });
    }
    while (motor.pending === pending && motor.moves.size > 0) await Promise.allSettled(motor.moves);
    if (motor.pending !== pending) return;

    // No await between this check and the write, so nothing can cancel in between.
    motor.pending = undefined;
    motor.sent++;
    const write = writeAttribute(entity, attribute, value, false);
    motor.moves.add(write);
    try {
        await write;
    } finally {
        motor.moves.delete(write);
    }
}

/**
 * Cancels the pending move and sends stop at once. A move that is already being sent cannot be recalled and may reach the
 * device after the stop. In that case stop is sent again when that move has finished, unless a newer command was sent.
 */
async function stopMotor(entity) {
    const motor = getMotor(entity);
    cancelPendingMove(motor);
    const sent = ++motor.sent;
    const moves = [...motor.moves];
    const stop = () => writeAttribute(entity, ATTR_MOTOR_STATE, COVER_COMMANDS.STOP, true);
    if (moves.length === 0) return await stop();

    const [first] = await Promise.allSettled([stop(), ...moves]);
    if (motor.sent === sent) await stop();
    else if (first.status === 'rejected') throw first.reason;
}

/** Returns the up, down or stop command in `value`, or undefined if there is none. */
function getCoverCommand(value) {
    const command = String(value).toUpperCase();
    return Object.hasOwn(COVER_COMMANDS, command) ? command : undefined;
}

/**
 * The rack functions only accept a single device. A group command is a broadcast to all members, so nothing is sent.
 * Only an endpoint is accepted, everything else is refused.
 */
function deviceOnly(converter) {
    const guard = (convert) => async (entity, key, ...args) => {
        if (!isEndpoint(entity)) throw new Error(`'${key}' of the airer is not supported in groups, control the device directly`);
        return await convert(entity, key, ...args);
    };
    const result = {...converter};
    for (const method of ['convertSet', 'convertGet']) if (converter[method]) result[method] = guard(converter[method]);
    return result;
}

// Identical to the definition Zigbee2MQTT generates, do not remove anything.
const light = m.light({colorTemp: {range: [153, 370]}});

/**
 * Light converter for groups only. It must come before the `state` converter of the rack.
 * For groups Zigbee2MQTT ignores `endpoints` and uses the first converter with a matching key. Without this one the
 * `state` converter of the rack would receive the ON/OFF of a group.
 * For a single device the endpoint name must match. This name does not exist, so it is never selected.
 * Moving the light to the front is not enough: it has no `endpoints` and would receive `state_airer`.
 */
const GROUP_LIGHT = {...light.toZigbee.find((c) => c.key.includes('state')), endpoints: ['group_only']};

const airerToZigbee = [
    {
        // Read-only, the motor is controlled with state_airer.
        key: ['motor_state'],
        convertGet: async (entity) => {
            await entity.read(CLUSTER, [ATTR_MOTOR_STATE], LUMI);
        },
    },
    {
        key: ['state'],
        endpoints: [AIRER],
        convertSet: async (entity, key, value) => {
            const command = getCoverCommand(value);
            if (!command) throw new Error(`Invalid airer command '${value}', use OPEN, CLOSE or STOP`);
            if (command === 'STOP') await stopMotor(entity);
            else await moveMotor(entity, ATTR_MOTOR_STATE, COVER_COMMANDS[command]);
        },
        convertGet: async (entity) => {
            await entity.read(CLUSTER, [ATTR_MOTOR_STATE, ATTR_POSITION], LUMI);
        },
    },
    {
        key: ['position'],
        endpoints: [AIRER],
        convertSet: async (entity, key, value, meta) => {
            // Numbers only, so that null, '' etc. are not converted to 0 and lower the rack to the bottom.
            if (typeof value !== 'number' || !(value >= 0 && value <= 100)) {
                throw new Error(`Invalid airer position '${value}', use a number from 0 to 100`);
            }
            // Zigbee2MQTT handles the properties of one message one after another. Waiting here would delay a stop in the same
            // message, and a position after it would start the rack again. The explicit command wins.
            const command = getCoverCommand(meta?.message?.state);
            if (command) throw new Error(`Airer position '${value}' ignored, the same message contains ${command}`);
            await moveMotor(entity, ATTR_POSITION, 100 - Math.round(value), POSITION_DEBOUNCE_MS);
        },
        convertGet: async (entity) => {
            await entity.read(CLUSTER, [ATTR_POSITION], LUMI);
        },
    },
    // One converter per switch: Zigbee2MQTT uses each converter only once per message.
    ...Object.entries(SWITCHES).map(([name, {attribute, retryOff}]) => ({
        key: [name],
        convertSet: async (entity, key, value) => {
            if (typeof value !== 'boolean') throw new Error(`Invalid ${name} value '${value}', use true or false`);
            await writeAttribute(entity, attribute, value ? 1 : 0, !value && retryOff);
        },
        convertGet: async (entity) => {
            await entity.read(CLUSTER, [attribute], LUMI);
        },
    })),
];

const toZigbee = [GROUP_LIGHT, ...airerToZigbee.map(deviceOnly)];

export default {
    zigbeeModel: ['lumi.airer.acn001'],
    model: 'ZNLYJ13LM',
    vendor: 'Aqara',
    description: 'Smart clothes drying rack H1',
    extend: [
        // Only registers the name of 0xFCC0 locally, sends no Zigbee message.
        lumiModernExtend.addManuSpecificLumiCluster(),
        // These three are identical to the definition Zigbee2MQTT generates, do not remove anything.
        m.occupancy(),
        m.identify(),
        light,
    ],
    // `default` must come first, otherwise Zigbee2MQTT stores the light state of a group in state_airer and the cover in
    // Home Assistant becomes ON/OFF.
    endpoint: () => ({default: 1, [AIRER]: 1}),
    fromZigbee,
    toZigbee,
    // The device was removed or Zigbee2MQTT stops: do not send a pending move anymore.
    onEvent: (event) => {
        if (event.type !== 'stop') return;
        const motor = globalStore.getValue(`${event.data.ieeeAddr}_1`, MOTOR_STORE_KEY);
        if (motor) cancelPendingMove(motor);
    },
    exposes: [
        // The Home Assistant cover uses this property to show opening/closing, so it needs the same suffix.
        e
            .enum('motor_state', ea.STATE_GET, [...Object.values(MOTOR_STATES), 'unknown'])
            .withDescription('Reported motor state (read-only)')
            .withEndpoint(AIRER),
        e
            .cover_position()
            .setAccess('state', ea.ALL)
            .withEndpoint(AIRER),
        e.binary('air_drying', ea.ALL, true, false).withDescription('Air drying'),
        e
            .binary('heat_drying', ea.ALL, true, false)
            .withDescription('Heat drying, the device may keep running for a while after it is turned off'),
        e.binary('disinfection', ea.ALL, true, false).withDescription('UV disinfection'),
    ],
    meta: {
        // It is unknown what triggers occupancy. Keep the property, but do not present it as presence in Home Assistant.
        overrideHaDiscoveryPayload: (payload) => {
            if (payload.device_class === 'occupancy') payload.device_class = 'running';
        },
    },
    ota: true,
};
