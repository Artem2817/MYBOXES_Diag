"""Decode the versioned CAN observation collected by each bench firmware role."""
from base64 import b64decode
from binascii import Error
import json
from struct import error as StructError, unpack

_WORDS = '''
schema baseline_gpio base_cccr base_ir base_txfqs base_rxf0s base_rxf1s
ready_ms ready_gpio clock CCCR TEST NBTP DBTP GFC SIDFC XIDFC XIDAM IE RXF0C RXF1C TXBC
sends send_ms send_id send_meta send_result send_txfqs send_txbrp
rx_count rx_ms rx_fifo rx_header0 rx_header1 software_rx software_verdict software_id
ir_seen tx_complete tx_ms tx_bto
error_polls first_error_ms PSR ECR error_ir error_txbrp cel_total
final_ms final_gpio end_cccr end_ir end_txfqs end_txbrp end_txbto end_txbcf end_rxf0s end_rxf1s
logical valid tx_header0 tx_header1 tx_header_valid rcc_cr rcc_d2ccip1r ccu_ccfg init_exit_ms init_exit_gpio init_exit_cccr
'''.split()

_IR = ('RF0N RF0W RF0F RF0L RF1N RF1W RF1F RF1L HPM TC TCF TFE TEFN TEFW TEFF TEFL '
       'TSW MRAF TOO DRX BEC BEU ELO EP EW BO WDI PEA PED ARA').split()
_LEC = ('без ошибки', 'stuff', 'form', 'ACK', 'bit 1', 'bit 0', 'CRC', 'нет нового события')
_PHASES = {
    'baseline': 'До подготовки', 'init_exit': 'Перед выходом из INIT', 'ready': 'Готовность и конфигурация', 'first_send': 'Первая попытка передачи',
    'first_fifo_rx': 'Первый кадр из аппаратного FIFO', 'first_tx_complete': 'Первая аппаратная передача TC',
    'first_error': 'Первая выборка ошибки', 'before_cleanup': 'Снимок перед очисткой',
}


def _bits(value, **fields):
    return {name: (value >> start) & ((1 << width) - 1) for name, (start, width) in fields.items()}


def _named_bits(value, names):
    return {name: bool(value & (1 << bit)) for bit, name in names.items()}


def _decoded(name, value):
    if name in ('IR', 'IE'):
        return [flag for bit, flag in enumerate(_IR) if value & (1 << bit)]
    if name == 'PSR':
        result = _bits(value, LEC=(0, 3), ACT=(3, 2), EP=(5, 1), EW=(6, 1), BO=(7, 1), DLEC=(8, 3),
                       RESI=(11, 1), RBRS=(12, 1), RFDF=(13, 1), PXE=(14, 1), TDCV=(16, 7))
        result['LEC_type'] = _LEC[result['LEC']]
        result['DLEC_type'] = _LEC[result['DLEC']]
        result['ACT_state'] = ('синхронизация', 'ожидание', 'приём', 'передача')[result['ACT']]
        return result
    if name == 'ECR':
        return _bits(value, TEC=(0, 8), REC=(8, 7), RP=(15, 1), CEL=(16, 8))
    if name == 'CCCR':
        return _named_bits(value, {0:'INIT', 1:'CCE', 2:'ASM', 3:'CSA', 4:'CSR', 5:'MON', 6:'DAR',
                                   7:'TEST', 8:'FDOE', 9:'BRSE', 12:'PXHD', 13:'EFBI', 14:'TXP', 15:'NISO'})
    if name == 'TEST':
        return _bits(value, LBCK=(4, 1), TX=(5, 2), RX=(7, 1))
    if name == 'NBTP':
        return _bits(value, NTSEG2_minus_1=(0, 7), NTSEG1_minus_1=(8, 8), NBRP_minus_1=(16, 9), NSJW_minus_1=(25, 7))
    if name == 'DBTP':
        return _bits(value, DSJW_minus_1=(0, 4), DTSEG2_minus_1=(4, 4), DTSEG1_minus_1=(8, 5),
                     DBRP_minus_1=(16, 5), TDC=(23, 1))
    if name == 'TXFQS':
        return _bits(value, TFFL=(0, 6), TFGI=(8, 5), TFQPI=(16, 5), TFQF=(21, 1))
    if name in ('TXBRP', 'TXBTO', 'TXBCF'):
        return [index for index in range(32) if value & (1 << index)]
    if name in ('RXF0S', 'RXF1S'):
        fifo = name[3]
        return _bits(value, fill=(0, 7), get_index=(8, 6), put_index=(16, 6), full=(24, 1),
                     lost=(25, 1), **({'DMS': (30, 2)} if fifo=='1' else {}))
    if name in ('RXF0C', 'RXF1C'):
        return _bits(value, start_words=(2, 14), size=(16, 7), watermark=(24, 7), overwrite=(31, 1))
    if name == 'GFC':
        return _bits(value, RRFE=(0, 1), RRFS=(1, 1), ANFE=(2, 2), ANFS=(4, 2))
    if name in ('SIDFC', 'XIDFC'):
        return _bits(value, start_words=(2, 14), filter_elements=(16, 8 if name == 'SIDFC' else 7))
    if name == 'XIDAM':
        return {'extended_id_mask': f'0x{value & 0x1fffffff:08X}'}
    if name == 'TXBC':
        return _bits(value, start_words=(2, 14), NDTB=(16, 6), TFQS=(24, 6), TFQM=(30, 1))
    if name == 'RCC_CR':
        return _bits(value, HSEON=(16, 1), HSERDY=(17, 1))
    if name == 'RCC_D2CCIP1R':
        return _bits(value, FDCANSEL=(28, 2))
    if name == 'FDCAN_CCU_CCFG':
        return _bits(value, CDIV=(16, 4))
    return None


def _registers(values, pairs):
    registers = {}
    for name, key in pairs:
        value = values[key]
        item = {'raw': f'0x{value:08X}'}
        decoded = _decoded(name, value)
        if decoded is not None:
            item['decoded'] = decoded
        registers[name] = item
    return registers


def _rx_frame(header0, header1):
    extended = bool(header0 & (1 << 30))
    return {'header0': f'0x{header0:08X}', 'header1': f'0x{header1:08X}',
            'id': f'0x{header0 & 0x1fffffff:X}' if extended else f'0x{(header0 >> 18) & 0x7ff:X}',
            'extended': extended, 'remote': bool(header0 & (1 << 29)), 'ESI': bool(header0 & (1 << 31)),
            **_bits(header1, DLC=(16, 4), BRS=(20, 1), FDF=(21, 1), filter_index=(24, 7), ANMF=(31, 1))}


def decode_trace(encoded, role, profile, channel, nonce):
    if not isinstance(encoded, str) or len(encoded) not in (336, len(_WORDS) * 16 // 3):
        return None
    try:
        raw = b64decode(encoded, validate=True)
        words = len(raw) // 4
        values = dict(zip(_WORDS[:words], unpack(f'<{words}I',raw), strict=True))
    except (Error, ValueError, StructError):
        return None
    if values['schema'] != 1 or channel not in (1, 2) or values['logical'] != channel:
        return None
    v = values
    valid = v['valid']
    clock_proof = None
    init_exit = None
    if valid & 16 and words == len(_WORDS):
        expected_offset = (channel-1)*0x40
        checked_init_exit = v['init_exit_ms'] != 0xffffffff
        init_exit_verified = v['init_exit_gpio']==0 and v['init_exit_cccr']==0x43 if checked_init_exit else None
        clock_proof = {
            'backend': 'bench_classic_hse',
            'ready_signature_match': bool(v['rcc_cr'] & (1<<17)) and not (v['rcc_d2ccip1r'] & (3<<28))
                and not (v['ccu_ccfg'] & (15<<16)) and v['clock']==8000000
                and v['CCCR']==0x40 and v['NBTP']==0xc01 and v['GFC']==3
                and v['RXF0C']==(0x30000 | expected_offset) and v['TXBC']==(0x10030 | expected_offset)
                and v['ready_gpio']==0 and init_exit_verified is not False,
            'init_exit_verified':init_exit_verified,
            'registers': _registers(v,[('RCC_CR','rcc_cr'),('RCC_D2CCIP1R','rcc_d2ccip1r'),('FDCAN_CCU_CCFG','ccu_ccfg')]),
        }
        if checked_init_exit:
            init_exit = {'ms':v['init_exit_ms'],'gpio_silent':v['init_exit_gpio'],
                         'registers':_registers(v,[('CCCR','init_exit_cccr')])}
    registers = lambda names, prefix='': _registers(v, [(name, prefix + name.lower()) for name in names.split()])
    clock = v['clock'] if valid & 2 else None
    timing = _bits(v['NBTP'], tseg1=(8, 8), tseg2=(0, 7), brp=(16, 9))
    nominal = clock / ((timing['brp']+1)*(timing['tseg1']+timing['tseg2']+3)) if clock else None
    baseline = {'ms':0, 'gpio_silent':v['baseline_gpio'],
                'registers':registers('CCCR IR TXFQS RXF0S RXF1S','base_') if valid & 1 else None}
    ready = {'ms':v['ready_ms'], 'gpio_silent':v['ready_gpio'], 'clock_hz':clock, 'nominal_bitrate':nominal,
             'registers':_registers(v, [(name,name) for name in
                 'CCCR TEST NBTP DBTP GFC SIDFC XIDFC XIDAM IE RXF0C RXF1C TXBC'.split()]) if valid & 2 else None}
    if clock_proof:
        ready['backend_proof'] = clock_proof
    rc = v['send_result'] - (1 << 32) if v['send_result'] & (1 << 31) else v['send_result']
    send = {'ms':v['send_ms'], 'controller_result':rc, 'queued':rc==1, 'select_tx_available':bool(v['send_meta']&256),
            'id':f'0x{v["send_id"]:X}', 'DLC':v['send_meta']&15, 'hal_io_flags':v['send_meta']>>16,
            'registers':registers('TXFQS TXBRP','send_') if valid & 8 else None}
    tx_frame = _rx_frame(v['tx_header0'],v['tx_header1']) if v['tx_header_valid'] else None
    if tx_frame is not None:
        del tx_frame['filter_index'], tx_frame['ANMF']
        tx_frame.update(_bits(v['tx_header1'], EFC=(23, 1), marker=(24, 8)))
    send['first_message_ram_header'] = tx_frame
    first_fifo = {'ms':v['rx_ms'], 'fifo':v['rx_fifo'], **_rx_frame(v['rx_header0'],v['rx_header1'])}
    tx = {'ms':v['tx_ms'], 'registers':_registers(v,[('TXBTO','tx_bto')])}
    error = {'ms':v['first_error_ms'], 'registers':_registers(v,[('PSR','PSR'),('ECR','ECR'),('IR','error_ir'),('TXBRP','error_txbrp')])}
    end = {'ms':v['final_ms'], 'gpio_silent':v['final_gpio'],
           'registers':registers('CCCR IR TXFQS TXBRP TXBTO TXBCF RXF0S RXF1S','end_') if valid & 4 else None}
    return {'schema':1, 'role':role, 'profile':profile, 'fdcan':channel, 'attempt_nonce':nonce,
            'baseline':baseline, 'init_exit':init_exit, 'ready': ready if v['ready_ms'] != 0xffffffff else None,
            'first_send':send if v['sends'] else None, 'first_fifo_rx':first_fifo if v['rx_count'] else None,
            'first_tx_complete':tx if v['tx_complete'] else None, 'first_error':error if v['error_polls'] else None,
            'before_cleanup':end if v['final_ms'] != 0xffffffff else None,
            'counters':{'send_calls':v['sends'], 'hardware_fifo_frames':v['rx_count'], 'software_rx_frames':v['software_rx'],
                        'tx_complete_irqs':v['tx_complete'], 'error_polls':v['error_polls'], 'cel_sum':v['cel_total']},
            'ir_seen':_registers(v,[('IR','ir_seen')])['IR'],
            'first_software_rx':{'id':f'0x{v["software_id"]:X}',
                                 'verdict':{1:'принадлежит попытке',2:'другой ID',3:'не совпала длина или данные'}.get(v['software_verdict'])}
                                if v['software_rx'] else None}


def expand_evidence(evidence, profile):
    if not any(key in evidence for key in ('can_tester_log', 'can_dut_log')):
        return evidence
    result = dict(evidence)
    observations = {}
    for role, board in (('tester','v2_tester'), ('dut',profile)):
        encoded = result.pop(f'can_{role}_log', None)
        observations[role] = decode_trace(encoded,role,board,evidence.get('channel'),evidence.get('nonce'))
    if any(observations.values()):
        result['fdcan'] = observations
    return result


def detail_text(observations):
    if not isinstance(observations, dict) or not any(observations.values()):
        return ''
    lines = ['Время отсчитано от начала подготовки каждой роли. GPIO SILENT — чтение вывода MCU.']
    roles = [('tester','Тестер'), ('dut','DUT')]
    for key, label in roles:
        trace = observations.get(key)
        if isinstance(trace, dict):
            lines.append(f'{label} · {trace.get("profile")} · FDCAN{trace.get("fdcan")} · nonce {trace.get("attempt_nonce")}')
        else:
            lines.append(f'{label} · трасса не получена')
    for phase, title in _PHASES.items():
        lines.append('\n' + title)
        for key, label in roles:
            trace = observations.get(key)
            phase_data = trace.get(phase) if isinstance(trace,dict) else None
            value = json.dumps(phase_data,ensure_ascii=False,indent=2) if phase_data is not None else 'нет захвата'
            lines.append(f'{label} · {value}')
    lines.append('\nСчётчики и флаги, замеченные перед очисткой IR')
    for key, label in roles:
        trace = observations.get(key)
        if isinstance(trace, dict):
            data = {field:trace.get(field) for field in ('counters','ir_seen','first_software_rx')}
            lines.append(f'{label} · {json.dumps(data,ensure_ascii=False,indent=2)}')
    return '\n'.join(lines)
