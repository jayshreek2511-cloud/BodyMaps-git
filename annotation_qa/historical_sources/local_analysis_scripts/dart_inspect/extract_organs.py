"""
extract_organs.py — extract per-organ .nii.gz files from ATLAS-Net predictions

Usage:
    python extract_organs.py -i /path/to/predictions -o /path/to/output
    python extract_organs.py -i /path/to/predictions -o /path/to/output --organs liver spleen colon
    python extract_organs.py -i /path/to/predictions -o /path/to/output --labels 12 17 6
"""

import os
import argparse
import numpy as np
import nibabel as nib
from pathlib import Path

LABEL_MAP = {
    0:  'background',
    1:  'aorta',
    2:  'adrenal_gland_left',
    3:  'adrenal_gland_right',
    4:  'common_bile_duct',
    5:  'celiac_artery',
    6:  'colon',
    7:  'duodenum',
    8:  'gallbladder',
    9:  'inferior_vena_cava',
    10: 'kidney_left',
    11: 'kidney_right',
    12: 'liver',
    13: 'pancreas',
    14: 'pancreatic_duct',
    15: 'superior_mesenteric_artery',
    16: 'small_intestine',
    17: 'spleen',
    18: 'stomach',
    19: 'portal_splenic_vein',
    20: 'renal_vein_left',
    21: 'renal_vein_right',
    22: 'cbd_stent',
    23: 'pancreatic_pdac',
    24: 'pancreatic_cyst',
    25: 'pancreatic_pnet',
}

NAME_TO_LABEL = {v: k for k, v in LABEL_MAP.items()}


def extract_organs(pred_path, out_dir, labels_to_extract):
    img      = nib.load(pred_path)
    data     = np.asarray(img.dataobj, dtype=np.int16)
    affine   = img.affine
    header   = img.header
    case     = Path(pred_path).name.replace('.nii.gz', '').replace('.nii', '')
    case_dir = Path(out_dir) / case
    case_dir.mkdir(parents=True, exist_ok=True)

    extracted = 0
    for label in labels_to_extract:
        organ_name = LABEL_MAP.get(label)
        if organ_name is None or organ_name == 'background':
            continue

        mask = (data == label).astype(np.uint8)
        if mask.sum() == 0:
            print(f'  [{case}] {organ_name}: empty — skipping')
            continue

        out_path = case_dir / f'{organ_name}.nii.gz'
        nib.save(nib.Nifti1Image(mask, affine, header), str(out_path))
        print(f'  [{case}] {organ_name}: {int(mask.sum()):,} voxels → {out_path.name}')
        extracted += 1

    return extracted


def main():
    parser = argparse.ArgumentParser(
        description='Extract per-organ binary masks from ATLAS-Net predictions (TotalSeg-style output)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Extract all organs from all predictions in a folder:
  python extract_organs.py -i ./predictions -o ./organs

  # Extract only specific organs by name:
  python extract_organs.py -i ./predictions -o ./organs --organs liver spleen colon pancreas

  # Extract specific organs by label index:
  python extract_organs.py -i ./predictions -o ./organs --labels 12 17 6 13

  # List all available organ names and their label indices:
  python extract_organs.py --list
        """
    )
    parser.add_argument('-i', '--input',   help='Folder containing prediction .nii.gz files')
    parser.add_argument('-o', '--output',  help='Output folder (per-case subdirectories are created)')
    parser.add_argument('--organs', nargs='+', default=None,
                        metavar='organ_name',
                        help='Organ names to extract (e.g. liver spleen colon). Default: all.')
    parser.add_argument('--labels', nargs='+', type=int, default=None,
                        metavar='label_index',
                        help='Label indices to extract (e.g. 12 17 6). Overrides --organs if both given.')
    parser.add_argument('--list', action='store_true',
                        help='Print available organ names and label indices then exit')
    args = parser.parse_args()

    if args.list:
        print(f'\n{"Label":>6}  Organ')
        print('-' * 40)
        for lbl, name in LABEL_MAP.items():
            if lbl == 0: continue
            print(f'{lbl:>6}  {name}')
        return

    if not args.input or not args.output:
        parser.error('--input and --output are required unless using --list')

    # resolve which labels to extract
    if args.labels:
        labels_to_extract = args.labels
        unknown = [l for l in labels_to_extract if l not in LABEL_MAP]
        if unknown:
            parser.error(f'Unknown label indices: {unknown}. Use --list to see valid labels.')
    elif args.organs:
        labels_to_extract = []
        unknown = []
        for name in args.organs:
            lbl = NAME_TO_LABEL.get(name)
            if lbl is None:
                unknown.append(name)
            else:
                labels_to_extract.append(lbl)
        if unknown:
            parser.error(f'Unknown organ names: {unknown}. Use --list to see valid names.')
    else:
        labels_to_extract = [l for l in LABEL_MAP if l != 0]

    # find all prediction files
    input_dir = Path(args.input)
    pred_files = sorted(list(input_dir.glob('*.nii.gz')) + list(input_dir.glob('*.nii')))
    if not pred_files:
        print(f'No .nii.gz files found in {input_dir}')
        return

    print(f'Found {len(pred_files)} prediction(s)')
    print(f'Extracting {len(labels_to_extract)} organ(s): '
          f'{[LABEL_MAP[l] for l in labels_to_extract]}')
    print(f'Output: {args.output}\n')

    total_extracted = 0
    for pred_path in pred_files:
        print(f'Processing: {pred_path.name}')
        n = extract_organs(str(pred_path), args.output, labels_to_extract)
        total_extracted += n

    print(f'\nDone — {total_extracted} organ mask(s) saved across {len(pred_files)} case(s)')


if __name__ == '__main__':
    main()