# -*- coding: utf-8 -*-
"""Explorer v2: correct multi-layout frame extraction + type inventory."""
import sys, re, collections

HEX_RE = re.compile(r'[0-9A-Fa-f]{2}')


def load_lines(path):
    with open(path, 'rb') as f:
        raw = f.read()
    for enc in ('utf-8-sig', 'gbk', 'latin-1'):
        try:
            return raw.decode(enc).splitlines(), enc
        except UnicodeDecodeError:
            continue
    return [], '?'


def split_line(line):
    """Return (ts, dir, payload_bytes) or None."""
    m = re.match(r'\s*(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}[.,]\d+)\s+([A-Za-z]+)[_ ]?(\d+)?\s*:\s*(.*)$', line)
    if not m:
        return None
    body = m.group(4)
    toks = HEX_RE.findall(body)
    if not toks:
        return None
    return m.group(1), m.group(2).upper(), m.group(3), bytes(int(t, 16) for t in toks)


def frames_101(data):
    i, n = 0, len(data)
    while i < n:
        if data[i] == 0x68 and i + 3 < n and data[i+1] == data[i+2] and data[i+3] == 0x68:
            L = data[i+1]
            end = i + 4 + L + 2  # cs + 0x16
            if end <= n and data[end-1] == 0x16:
                yield data[i:end]
                i = end
                continue
        i += 1


def frames_104(data):
    i, n = 0, len(data)
    while i < n:
        if data[i] == 0x68 and i + 1 < n:
            L = data[i+1]
            if 4 <= L <= 253 and i + 2 + L <= n:
                yield data[i:i+2+L]
                i = i + 2 + L
                continue
        i += 1


TYPE_NAMES = {1:'M_SP_NA_1',2:'M_SP_TA_1',3:'M_DP_NA_1',4:'M_DP_TA_1',5:'M_ST_NA_1',6:'M_ST_TA_1',
7:'M_BO_NA_1',8:'M_BO_TA_1',9:'M_ME_NA_1',10:'M_ME_TA_1',11:'M_ME_NB_1',12:'M_ME_TB_1',13:'M_ME_NC_1',
14:'M_ME_TC_1',15:'M_IT_NA_1',16:'M_IT_TA_1',17:'M_EP_TA_1',18:'M_EP_TB_1',19:'M_EP_TC_1',20:'M_PS_NA_1',
21:'M_ME_ND_1',30:'M_SP_TB_1',31:'M_DP_TB_1',32:'M_ST_TB_1',33:'M_BO_TB_1',34:'M_ME_TD_1',35:'M_ME_TE_1',
36:'M_ME_TF_1',37:'M_IT_TB_1',38:'M_EP_TD_1',39:'M_EP_TE_1',40:'M_EP_TF_1',45:'C_SC_NA_1',46:'C_DC_NA_1',
47:'C_RC_NA_1',48:'C_SE_NA_1',49:'C_SE_NB_1',50:'C_SE_NC_1',51:'C_BO_NA_1',58:'C_SC_TA_1',59:'C_DC_TA_1',
60:'C_RC_TA_1',61:'C_SE_TA_1',62:'C_SE_TB_1',63:'C_SE_TC_1',64:'C_BO_TA_1',70:'M_EI_NA_1',100:'C_IC_NA_1',
101:'C_CI_NA_1',102:'C_RD_NA_1',103:'C_CS_NA_1',104:'C_TS_NA_1',105:'C_RP_NA_1',106:'C_CD_NA_1',
107:'C_TS_TA_1',110:'P_ME_NA_1',111:'P_ME_NB_1',112:'P_ME_NC_1',113:'P_AC_NA_1',120:'F_FR_NA_1',
121:'F_SR_NA_1',122:'F_SC_NA_1',123:'F_LS_NA_1',124:'F_AF_NA_1',125:'F_SG_NA_1',126:'F_DR_TA_1',127:'F_SC_NB_1'}


def main(path):
    lines, enc = load_lines(path)
    types = collections.Counter()
    layouts = collections.Counter()
    samples = {}
    nframes = 0
    for line in lines:
        sp = split_line(line)
        if not sp:
            continue
        ts, d, num, payload = sp
        for fr in frames_101(payload):
            nframes += 1
            # try layouts: (la, cot, ca, ioa)
            best = None
            for la in (1, 2):
                for cot in (1, 2):
                    for ca in (1, 2):
                        for ioa in (2, 3):
                            hdr = 1 + la + 1 + 1 + cot + ca + ioa
                            if len(fr) - 2 - hdr <= 0:
                                continue
                            asdu = fr[1+1+1+1:]  # placeholder
                            ti = fr[4 + la]
                            if ti in TYPE_NAMES:
                                best = (la, cot, ca, ioa)
            if best:
                layouts[best] += 1
                la, cot, ca, ioa = best
                ti = fr[4+la]
                types[(ti, TYPE_NAMES[ti])] += 1
                if ti not in samples:
                    samples[ti] = fr.hex(' ')
    print('file', path, 'enc', enc, 'frames', nframes)
    print('layouts', layouts.most_common())
    for (ti, nm), c in sorted(types.items(), key=lambda x: -x[1]):
        print(f'  {ti:3d} 0x{ti:02X} {nm:12s} {c:5d}  {samples[ti]}')


if __name__ == '__main__':
    main(sys.argv[1])
