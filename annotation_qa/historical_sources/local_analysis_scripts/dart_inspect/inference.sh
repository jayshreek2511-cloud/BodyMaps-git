#!/bin/bash
# ATLAS-Net inference script
# Usage: bash inference.sh
# Input scans must be in ./nnUNet_eval/Dataset001_ATLASNet/imagesTs/ named {case_id}_0000.nii.gz
# Output predictions will be saved to ./nnUNet_predictions/

export nnUNet_raw=$(pwd)/nnUNet_raw
export nnUNet_preprocessed=$(pwd)/nnUNet_preprocessed
export nnUNet_results=$(pwd)/nnUNet_results

mkdir -p $nnUNet_raw $nnUNet_preprocessed nnUNet_predictions

INPUT_DIR=$(pwd)/nnUNet_eval/Dataset001_ATLASNet/imagesTs

nnUNetv2_predict_from_modelfolder \
    -i $INPUT_DIR \
    -o $(pwd)/nnUNet_predictions \
    -m $(pwd)/nnUNet_results/Dataset001_ATLASNet/nnUNetTrainer__nnUNetPlans__3d_fullres \
    -f all \
    --continue_prediction \
    -chk checkpoint_final.pth \
    -npp 2 -nps 2

echo "Done. Predictions saved to ./nnUNet_predictions/"