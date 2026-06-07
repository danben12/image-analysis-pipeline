/*
 * Batch Bacterial Validation Macro (Multi-Level with Segmentations Check)
 * * Features:
 * - Iterates Root -> Chip -> Channel -> segmentations.
 * - CHECKS if "segmentations" folder exists inside the Channel folder.
 * - If found, processes .tif images inside "segmentations".
 * - Output: Creates "bacteria validation" folder DIRECTLY INSIDE the Channel folder.
 */

#@ File (label = "Root Folder containing Chip folders", style = "directory") rootDir

// 1. Get list of folders in the Root Directory
rootList = getFileList(rootDir);

print("\\Clear");
print("--- Starting Multi-Level Batch Processing ---");
print("Root Directory: " + rootDir);

// 2. Iterate through each Chip Folder
for (i = 0; i < rootList.length; i++) {
    // Construct full path
    currentPath = rootDir + File.separator + rootList[i];
    
    // Check if it is a folder
    if (endsWith(currentPath, File.separator) || File.isDirectory(currentPath)) {
        chipName = replace(rootList[i], "/", ""); 
        // We skip "bacteria validation" folders if they already exist at this level (legacy check)
        if (chipName != "bacteria validation") {
            processChipFolder(currentPath, chipName);
        }
    }
}

print("--- Batch Processing Complete ---");


// --- Helper Functions ---

function processChipFolder(chipPath, chipName) {
    // Ensure path ends with separator
    if (!endsWith(chipPath, File.separator)) {
        chipPath = chipPath + File.separator;
    }

    print("Found Chip: " + chipName);

    // Get list of potential Channel Folders inside the Chip
    chipContents = getFileList(chipPath);

    for (j = 0; j < chipContents.length; j++) {
        itemPath = chipPath + chipContents[j];
        itemName = replace(chipContents[j], "/", "");

        // Check if this item is a directory and NOT the validation folder itself
        if ((endsWith(itemPath, File.separator) || File.isDirectory(itemPath)) && itemName != "bacteria validation") {
            
            // We treat this as a "Channel Folder"
            processChannelFolder(itemPath, itemName);
        }
    }
}

function processChannelFolder(channelPath, channelName) {
    // Ensure path ends with separator
    if (!endsWith(channelPath, File.separator)) {
        channelPath = channelPath + File.separator;
    }

    // --- Check for "segmentations" folder ---
    segmentationsPath = channelPath + "segmentations" + File.separator;

    if (!File.isDirectory(segmentationsPath)) {
        // If "segmentations" does not exist, we skip this channel silently
        return; 
    }

    // --- NEW LOGIC: Output folder is INSIDE the channel folder ---
    channelOutputFolder = channelPath + "bacteria validation" + File.separator;
    
    if (!File.exists(channelOutputFolder)) {
        File.makeDirectory(channelOutputFolder);
    }

    print("   > Processing Channel: " + channelName + " (found 'segmentations')");

    // Get images from the SEGMENTATIONS folder
    images = getFileList(segmentationsPath);
    
    count = 0;
    for (k = 0; k < images.length; k++) {
        fileName = images[k];
        
        if (endsWith(fileName, ".tif")) {
            // Pass the segmentations path as the input folder
            processSingleImage(segmentationsPath, channelOutputFolder, fileName);
            count++;
        }
    }
    
    if (count > 0) {
        print("      Processed " + count + " images.");
    }
}

function processSingleImage(input_folder, output_folder, file) {
    // Standard processing logic
    open(input_folder + file);
    
    // Reset ROI Manager
    roiManager("reset");

    // Operations
    run("glasbey");
    run("Threshold...");
    setThreshold(2, 255);

    // Analyze
    run("Set Measurements...", "area perimeter redirect=None decimal=3");
    run("Analyze Particles...", "summarize add");

    // Save Result
    roiManager("save", output_folder + file + ".zip");
    
    close();
}