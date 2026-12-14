# ArtPop instrument reference data

This is a collection of example observing configurations. Check the per-file provenance and calibrate against the target observation before doing precision photometry.

## Roman WFI

NASA Goddard Space Flight Center's [2022 WFI optical models](https://asd.gsfc.nasa.gov/roman/wfi_obs_perf/PSF_20221019/) supply pixel-centered K0V PSFs at the centers of SCA02, SCA09 and SCA18. These are band-integrated optical simulations. See the [NASA scientific data policy](https://science.data.nasa.gov/about/license). The [Roman technical reference](https://github.com/RomanSpaceTelescope/roman-technical-information) supplies March 2024 effective collecting areas and AB zero points plus June 2024 zodiacal and thermal backgrounds under [CC0 1.0](https://github.com/RomanSpaceTelescope/roman-technical-information/blob/main/LICENSE.md). The background preset uses 1.5 times the tabulated minimum zodiacal rate plus internal thermal emission.

## Hubble and JWST

Credit NASA and STScI. The [ACS/WFC](https://www.stsci.edu/hst/instrumentation/acs/data-analysis/psf) and [WFC3](https://www.stsci.edu/hst/instrumentation/wfc3/data-analysis/psf) effective PSF libraries are empirical. A detector-sampled ePSF includes pixel response. Integrating it again as an optical PSF would broaden the core. The [NIRCam library](https://jwst-docs.stsci.edu/jwst-near-infrared-camera/nircam-performance/nircam-point-spread-functions) is a WebbPSF simulation with one representative wavefront and stellar spectrum. Focus, source spectrum, roll, field position, detector history and image processing can change the result. Follow the [STScI content use policy](https://www.stsci.edu/copyright) and cite the sources recorded in the index. No endorsement by NASA or STScI is implied.

## Effective-area curves and photometry

NASA and STScI supply the [NIRCam mean v5](https://jwst-docs.stsci.edu/jwst-near-infrared-camera/nircam-instrumentation/nircam-filters), [ACS/WFC](https://www.stsci.edu/hst/instrumentation/acs/instrument-design/system-throughputs) and [WFC3](https://www.stsci.edu/hst/instrumentation/wfc3/performance/throughputs) throughputs. The Hubble models have different reference epochs and the ACS curve represents the channel. See the description, profile identifier, source and collecting area for each entry. These representative curves are suitable for simulation. For a specific observation use the matching detector and time-dependent calibration.

Credit Vera C. Rubin Observatory LSST System Engineering for the [v1.9.2 baseline](https://github.com/lsst/throughputs/tree/v1.9.2/baseline), and NAOJ for [HSC v2018](https://hsc.mtk.nao.ac.jp/pipedoc/pipedoc_8_e/hsc_info_e/). See the [NAOJ usage terms](https://www.nao.ac.jp/en/terms/copyright.html). The index includes derived zero points, source URLs and file digests for these surveys. The client obtains their numeric tables directly from each observatory when explicitly requested. Both include a model atmosphere at 1.2 airmasses.

The PSF release contains the original FITS files and normalized detector kernels. Where available it also provides optical grids. ArtPop can fit extended wings on demand. Extrapolated light and illustrative seeing and sky values are ArtPop models.
