/*
 * Batch Droplet Segmentation Macro (Channel -> Sub-folder Selection Mode)
 * * Workflow:
 * 1. Scans Root -> Chip -> Finds "Channels". User selects Channel.
 * 2. Scans Root -> Chip -> Selected Channel -> Finds "Sub-folders". User selects Sub-folder.
 * 3. Iterates through all Chips, processing images in: Chip/Channel/SubFolder/
 * 4. Saves results in: Chip/Channel/Droplet_Results/ (Same level as SubFolder)
 * * Update: CSVs are aggregated per Chip and named 'ChipName.csv'.
 * * Update: Zips are named 'ImageName.zip'.
 */

#@ File (label = "Root Directory (containing Chip folders)", style = "directory") rootDir
#@ String(label = "Lens zoom", choices={"x10","x20","x40"}, description="x10 = 0.65 um,  x20 = 0.33 um,  x40 = 0.16 um",style="radioButtonHorizontal") known_distance
#@ String (label = "Unit?", description="What unit are you using?", value = "um") unit

// --- 1. Global Setup & Cleanup ---

// Closes ALL windows (including Results) - used between Chips
function CleanUp() { 
	roiManager("reset");
	run("Close All");
	wlist=getList("window.titles");
	wlength=lengthOf(wlist);
	for (i=0; i<wlength; i++) {
		if (wlist[i] != "log") {
			selectWindow(wlist[i]);
			run("Close");
		}
	}
}

CleanUp();
print("\\Clear");
print("--- Starting Batch Droplet Segmentation ---");

// Setting the scale logic
convert = 1.0;
if (known_distance=="x10") { convert=0.65; }
if (known_distance=="x20") { convert=0.33; }
if (known_distance=="x40") { convert=0.16; }

scale_string = "distance=1 known=" + convert + " unit=" + unit;
print("Scale set to: " + known_distance + " (1 px = " + convert + " " + unit + ")");


// --- 2. Step 1: Channel Selection ---

rootList = getFileList(rootDir);
availableChannels = newArray();
firstChipScanned = "";

// Scan the first valid chip folder to find channel options
for (i = 0; i < rootList.length; i++) {
    possibleChipPath = rootDir + File.separator + rootList[i];
    if (File.isDirectory(possibleChipPath)) {
        firstChipScanned = rootList[i];
        
        // Look inside this chip for subfolders (Channels)
        subList = getFileList(possibleChipPath);
        for (j = 0; j < subList.length; j++) {
            subPath = possibleChipPath + subList[j];
            subName = replace(subList[j], "/", ""); // Clean name
            subName = replace(subName, "\\", ""); 

            // Heuristic: It's a channel if it's a directory and NOT a results folder
            if (File.isDirectory(subPath) && subName != "Droplet_Results" && subName != "bacteria validation" && !startsWith(subName, ".")) {
                availableChannels = Array.concat(availableChannels, subName);
            }
        }
        
        // If we found channels, stop scanning
        if (availableChannels.length > 0) {
            break; 
        }
    }
}

if (availableChannels.length == 0) {
    exit("Error: No channel folders found inside the first chip folder (" + firstChipScanned + ").");
}

// Dialog 1: Select Channel
Dialog.create("Step 1: Select Channel");
Dialog.addMessage("Detected channels in: " + firstChipScanned);
Dialog.addChoice("Channel:", availableChannels);
Dialog.show();
targetChannelName = Dialog.getChoice();

print("Selected Channel: " + targetChannelName);


// --- 3. Step 2: Sub-folder Selection ---

// Now we look INSIDE the selected channel of the first chip to find sub-folders
pathToChannel = rootDir + File.separator + firstChipScanned + targetChannelName + File.separator;
availableSubFolders = newArray();

if (File.isDirectory(pathToChannel)) {
    subList = getFileList(pathToChannel);
    for (j = 0; j < subList.length; j++) {
        subPath = pathToChannel + subList[j];
        subName = replace(subList[j], "/", "");
        subName = replace(subName, "\\", "");

        // Filter valid sub-folders
        if (File.isDirectory(subPath) && subName != "Droplet_Results" && !startsWith(subName, ".")) {
            availableSubFolders = Array.concat(availableSubFolders, subName);
        }
    }
}

if (availableSubFolders.length == 0) {
    exit("Error: No sub-folders found inside the channel '" + targetChannelName + "'.\nChecked path: " + pathToChannel);
}

// Dialog 2: Select Sub-folder
Dialog.create("Step 2: Select Sub-folder");
Dialog.addMessage("Inside channel '" + targetChannelName + "', found these folders:");
Dialog.addChoice("Sub-folder containing images:", availableSubFolders);
Dialog.show();
targetSubFolder = Dialog.getChoice();

print("Selected Sub-folder: " + targetSubFolder);
print("-------------------------------------------------------------------");


// --- 4. Main Execution Loop ---

for (i = 0; i < rootList.length; i++) {
    // Construct full path to Chip
    currentChipPath = rootDir + File.separator + rootList[i];
    
    // Check if it is a directory
    if (endsWith(currentChipPath, File.separator) || File.isDirectory(currentChipPath)) {
        
        // Clean folder name to get Chip Name
        chipName = replace(rootList[i], "/", "");
        chipName = replace(chipName, "\\", ""); 
        
        if (!startsWith(chipName, ".")) {
             // Pass Chip, Channel, AND Sub-folder
            processTargetFolder(currentChipPath, chipName, targetChannelName, targetSubFolder);
        }
    }
}

print("--- Batch Processing Complete ---");
showMessage("Batch Processing Complete!");


// --- 5. Processing Function ---

function processTargetFolder(chipPath, chipName, channelName, subFolderName) {
    // Ensure path format
    if (!endsWith(chipPath, File.separator)) {
        chipPath = chipPath + File.separator;
    }

    // Path to the Channel folder (Parent of SubFolder)
    channelPath = chipPath + channelName + File.separator;

    // Path to the SPECIFIC SUB-FOLDER containing images
    targetPath = channelPath + subFolderName + File.separator;

    // Verify existence of the image folder
    if (!File.isDirectory(targetPath)) {
        print("   [SKIP] Target path not found: " + targetPath);
        return;
    }

    print("Processing Chip: " + chipName + " | " + channelName + " | " + subFolderName);

    // Create Output Directory Structure AT THE SAME LEVEL AS THE SUB-FOLDER (Inside Channel)
    mainOutputDir = channelPath + "Droplet_Results";
    
    if (!File.exists(mainOutputDir)) { File.makeDirectory(mainOutputDir); }
    
    tempDir = mainOutputDir + File.separator + "temp";
    if (!File.exists(tempDir)) { File.makeDirectory(tempDir); }
    
    zipDir = mainOutputDir + File.separator + "zip";
    if (!File.exists(zipDir)) { File.makeDirectory(zipDir); }
    
    csvDir = mainOutputDir + File.separator + "csv";
    if (!File.exists(csvDir)) { File.makeDirectory(csvDir); }

    // Clear Results Table for this Chip (Aggregation Mode)
    run("Clear Results");

    // Get all files in the TARGET folder
    targetFiles = getFileList(targetPath);
    
    count = 0;
    for (k = 0; k < targetFiles.length; k++) {
        fileName = targetFiles[k];
        
        // Process only TIF files
        if (endsWith(fileName, ".tif") || endsWith(fileName, ".tiff")) {
            print("   > Image: " + fileName);
            
            // We pass the output paths for Zips/Temp, but NOT CSV (saved later)
            processFile(targetPath, fileName, scale_string, tempDir, zipDir);
            count++;
        }
    }
    
    // Save Combined CSV for the Chip
    if (nResults > 0) {
        // Clean up Label Column
        for (r = 0; r < nResults; r++) {
            label = getResultLabel(r);
            colonIndex = indexOf(label, ":");
            if (colonIndex != -1) {
                newLabel = substring(label, colonIndex + 1);
                setResult("Label", r, newLabel);
            }
        }
        updateResults();
        
        // Save as ChipName.csv
        saveAs("Results", csvDir + File.separator + chipName + ".csv");
        print("   Saved Consolidated CSV: " + chipName + ".csv");
    }
    
    if (count == 0) {
        print("   [!] No TIF files found in " + targetPath);
    }
    
    // Full Cleanup (Closes results table and windows)
    CleanUp();
    print("-------------------------------------------------------------------");
}


// --- 6. Single File Processing Function ---

function processFile(inputDir, fileName, scaleSettings, tempOut, zipOut) {
    
    // Open the image
    open(inputDir + fileName);
    
    // Apply Scale
    run("Set Scale...", scaleSettings);
    
    // --- SEGMENTATION LOGIC ---
	run("8-bit");
	run("Enhance Local Contrast (CLAHE)");
	run("Gaussian Blur...", "sigma=5");
	run("Median...", "radius=5");
	setOption("ScaleConversions", true);
	
	setAutoThreshold("Default dark no-reset");
	run("Threshold...");
	
	// Breaking point 1
	waitForUser("Check Threshold", "Adjust threshold for: " + fileName + "\nClick OK to continue.");
	
	run("Convert to Mask");
	run("Fill Holes");
	run("Watershed");
	
	// Breaking point 2
	waitForUser("Manual Correction", "Manually adjust droplets (Draw/Fill).\nClick OK to continue.");
	
	// Save the mask
	saveAs("Tiff", tempOut + File.separator + "Mask_" + fileName);
	
	run("Fill Holes");
	
	// Measurements
	run("Set Measurements...", "area centroid display redirect=None decimal=3");
	
	setAutoThreshold("Default dark no-reset");
	run("Threshold...");
	run("Analyze Particles...", "size=400.00-Infinity exclude clear add");

    // --- SAVING RESULTS ---
    
    // 1. Measure (Adds to Global Results Table)
    roiManager("Measure");
    
    // 2. Save ZIP (Individual)
    baseName = replace(fileName, ".tif", "");
    baseName = replace(baseName, ".tiff", "");
    roiManager("save", zipOut + File.separator + baseName + ".zip");
    
    // 3. Local Cleanup (Close Images ONLY, Keep Results Open)
    roiManager("reset");
    
    // Close all open images (Mask and Original) without closing Results
    while (nImages > 0) {
        selectImage(nImages);
        close();
    }
}