# References to verify before submission

## Resolved for the EPSR paper (2026-11-13)
All `\tc{}` placeholders in `main.tex` are replaced. `refs.bib` has 27 entries, each cited, each checked against the publisher / DOI record (Crossref audit of 2026-10-31 in `documents/reference_audit.md`, plus web checks of the record and abstract on 2026-11-13). Every key is cited only for what its abstract or the project's reading notes (`documents/baselines/*_spec.md`) support.
- Harmonic restraint and alternatives: sharp1958, phadke1983 (flux restraint), lin2002 (waveform correlation), dashti2014 (adaptive multi-region), ieee_c37_91 (2021 edition, revision of 2008).
- Wavelet methods: ozgonenel2014 (wavelet packets + ANN), medeiros2016 (boundary DWT), medeiros2022 (Clarke-wavelet), noshad2014 (Clarke + DWT).
- CT saturation: kang2004 (third-difference detection, IEEE TPWRD 19(1)), hajipour2015 (compensation).
- Learned classifiers: shah2013 (SVM), simoes2021 (SVM + wavelet), tripathy2010 (PNN), ngaopitakkul2006 (DWT + BPNN, no DOI), shah2016 (random forest), afrasiabi2020 (CNN; also compares GRU), key2025 (stacked denoising autoencoders), alhamd2024 (wavelet + LSTM), cho2014 (GRU architecture).
- Methods / statistics: hochreiter1997, mallat1989, mcnemar1947, dietterich1998, holm1979, wilson1927, kapoor2023.
Decisions recorded with this pass:
1. The "five literature classifiers" are now called "five classifier families used in the transformer-protection literature, re-implemented on the same wavelet features rather than reproduced". Reason: the old attributions were wrong (Abdusalam 2022 has no random forest; Key 2025 has no GRU, see the specs). The random forest is now attributed to Shah & Bhalja 2016; the GRU to Cho et al. 2014, with Afrasiabi et al. 2020 noted as having used a GRU as a comparison model.
2. "Block-decomposition" detector in Limitations: no such method was found; the sentence now names the boundary-wavelet (medeiros2016) and Clarke-wavelet (medeiros2022) detectors. **Author: confirm that these are the two methods you meant.**
3. Statistics sentence: the code (`tools/compute_v4_statistics.py`, `n5_statistics.py`, Round 4 script) reports the exact binomial McNemar p-value; the corrected chi-square is computed but not used. "(continuity correction)" was therefore wrong and is replaced by "exact (binomial)"; Holm is now cited (holm1979).
4. Not used in the paper (unverifiable or wrong in the thesis list): ref2, ref5, ref10, ref18, ref31-35 (no record found), and the thesis attributions listed in `documents/reference_audit.md`. The thesis bibliography still needs the same correction separately.

## Thesis bibliography (original list, unchanged)

The paper currently contains real, checked-by-memory entries only for the items in `refs.bib` (still to be checked against the publisher record / DOI), and red `[cite: ...]` placeholders for everything else.
The 37 entries of the thesis bibliography (`latex_source/MIST_Thesis_LaTeX/MyReferences.bib`) are free-text notes. Their numbering is not consistent with the thesis text (for example the benchmark script cites Sharp and Glassburn as [7], while entry ref7 is a different paper), so none of them is used until each one is looked up. Candidate list:

- [ ] `ref1`: M. Alhamd, S. A. Shukri, and Z. A. M. Haniff, ``Advanced fault detection using improved wavelet analysis and long short-term memory networks for power system protection,'' \textit{IEEE Access}, vol.~12, pp.~1--15, 2024.
- [ ] `ref2`: ------, ``Fault detection in power transformers using improved wavelet analysis and LSTM deep learning,'' \textit{Int.\ J.\ Electr.\ Power Energy Syst.}, vol.~155, p.~109567, 2024.
- [ ] `ref3`: H. Atiyah, A. Mahmoud, and K. Melhi, ``Real-time internal defect detection using wavelet transform and deep learning LSTM for power transformer protection,'' \textit{Energies}, vol.~16, no.~8, p.~3521, 2023.
- [ ] `ref4`: P. M. Anderson, \textit{Power System Protection}. New York, NY: IEEE Press/McGraw-Hill, 1999.
- [ ] `ref5`: K. Sudha and A. K. Pradhan, ``Wavelet transform-based technique for detection and classification of power system disturbances,'' \textit{Int.\ J.\ Emerg.\ Electr.\ Power Syst.}, vol.~8, no.~5, pp.~1--22, 2007.
- [ ] `ref6`: M. Ozgonenel, D. Thomas, and W. Z. Black, ``Transformer differential protection using wavelet transform based on Daubechies mother wavelet,'' \textit{Electr.\ Power Syst.\ Res.}, vol.~104, pp.~121--131, 2014.
- [ ] `ref7`: Y. Wang, X. Yin, H. Zhang, and D. Chen, ``Variable data-window Phaselet algorithm based transformer differential protection,'' \textit{IEEE Trans.\ Power Del.}, vol.~26, no.~4, pp.~2648--2656, 2011.
- [ ] `ref8`: Z. Huang, S. Chen, S. Guo, and H. Yin, ``Transformer differential protection based on self-adaptive biased characteristic curve,'' \textit{Power Syst.\ Prot.\ Control}, vol.~44, no.~16, pp.~11--17, 2016.
- [ ] `ref9`: M. Tripathy, R. P. Maheshwari, and H. K. Verma, ``Power transformer differential protection based on optimal probabilistic neural network,'' \textit{IEEE Trans.\ Power Del.}, vol.~25, no.~1, pp.~102--112, 2010.
- [ ] `ref10`: A. Prataprao, S. Khedkar, and S. Barve, ``A review on fault classification methodologies in power transformer,'' \textit{Int.\ J.\ Eng.\ Adv.\ Technol.}, vol.~9, no.~1, pp.~7102--7109, 2019.
- [ ] `ref11`: M. Abdusalam, K. F. Ali, and W. M. El-Hawary, ``A new hybrid machine learning method for detecting faults in power transformers,'' \textit{Energies}, vol.~15, no.~5, p.~1672, 2022.
- [ ] `ref12`: J. Wang, Y. Liu, Z. Li, and B. Wang, ``Reinforcement learning based early classification for power transformer fault detection,'' \textit{Expert Syst.\ Appl.}, vol.~258, p.~124521, 2025.
- [ ] `ref13`: F. Simoes, D. V. Coury, and F. B. Costa, ``Transformer differential protection using support vector machine and wavelet transform,'' \textit{Electr.\ Power Syst.\ Res.}, vol.~192, p.~106916, 2021.
- [ ] `ref14`: S. Suliman, A. Mohamed, and H. Shareef, ``Discrimination between inrush current and internal fault in power transformer using discrete wavelet transform,'' \textit{Indones.\ J.\ Electron.}, vol.~3, no.~2, pp.~59--65, 2021.
- [ ] `ref15`: W. Rebizant, J. Szafran, and A. Wiszniewski, ``Transformer differential protection with neural network based inrush stabilization,'' \textit{WSEAS Trans.\ Circuits Syst.}, vol.~6, no.~4, pp.~537--544, 2007.
- [ ] `ref16`: M. Afrasiabi, D. Afrasiabi, M. Mohammadi, and M. Karimi, ``Integration of accelerated deep neural network into power transformer differential protection,'' \textit{IEEE Trans.\ Ind.\ Informat.}, vol.~16, no.~12, pp.~7363--7374, 2020.
- [ ] `ref17`: A. Raichura and S. Paithankar, ``Improved transformer differential protection by adaptive pickup,'' \textit{Aust.\ J.\ Electr.\ Electron.\ Eng.}, vol.~17, no.~2, pp.~109--119, 2020.
- [ ] `ref18`: E. C. M. Costa, S. C. A. Alves, and R. L. A. Ribeiro, ``Identification of inrush currents in power transformers using wavelet transform and artificial neural networks,'' \textit{J.\ Control Autom.\ Electr.\ Syst.}, vol.~24, no.~5, pp.~636--645, 2013.
- [ ] `ref19`: A. Ngaopitakkul and A. Kunakorn, ``Internal fault classification in power transformers using discrete wavelet transform and back-propagation neural networks,'' \textit{Int.\ J.\ Comput.\ Appl.}, vol.~28, no.~5, pp.~15--22, 2006.
- [ ] `ref20`: S. Subramanian, M. S. Kalavathi, and C. Sharmeela, ``Wavelet packet transform and support vector machine based discrimination between magnetizing inrush and internal faults,'' \textit{Math.\ Probl.\ Eng.}, vol.~2010, pp.~1--13, 2010.
- [ ] `ref21`: H. Dashti and M. Sanaye-Pasand, ``A multi-region adaptive differential relay for power transformer protection,'' \textit{IEEE Trans.\ Power Del.}, vol.~29, no.~5, pp.~2165--2174, 2014.
- [ ] `ref22`: A. Shahbazi, A. A. Samad, and P. R. Sharma, ``A self-adaptive biased characteristic curve method for power transformer differential protection,'' \textit{Int.\ J.\ Comput.\ Theory Appl.}, vol.~11, no.~4, pp.~321--331, 2022.
- [ ] `ref23`: Y. Key, Z. Li, X. Wang, and L. Chen, ``Dual deep neural network for discriminating internal faults and inrush currents in power transformer differential protection,'' \textit{IEEE Access}, vol.~13, pp.~11234--11246, 2025.
- [ ] `ref24`: A. Oztekin, O. Kilic, and S. Bircan, ``Power transformer differential protection with wavelet transform and difference function,'' \textit{Energy Sci.\ Technol.\ Int.\ J.}, vol.~13, no.~1, pp.~45--58, 2025.
- [ ] `ref25`: P. Chiradeja, A. Ngaopitakkul, and C. Pothisarn, ``Probabilistic neural network with wavelet transform for transformer protection using high-frequency components,'' \textit{Appl.\ Sci.}, vol.~11, no.~6, p.~2633, 2021.
- [ ] `ref26`: H. Noshad, M. Razaz, and S. G. Seifossadat, ``A new algorithm considering ultra-saturation phenomenon for differential protection of power transformers,'' \textit{Int.\ J.\ Electron.\ Electr.\ Power}, vol.~7, no.~2, pp.~51--61, 2019.
- [ ] `ref27`: Y. Yubo, C. Deshu, X. Zhenyu, and O. P. Malik, ``Adaptive variable window algorithm for power transformer differential protection,'' \textit{IEEE Trans.\ Power Del.}, vol.~20, no.~3, pp.~1790--1798, 2005.
- [ ] `ref28`: S. Hayder, K. S. R. Rao, and S. S. Yadav, ``Universal adaptive differential protection for regulating transformers,'' \textit{IEEE Trans.\ Power Del.}, vol.~23, no.~4, pp.~1976--1983, 2008.
- [ ] `ref29`: M. Bukhari, M. Asghar, and A. Ahmad, ``Empirical wavelet transform based intelligent protection scheme for microgrids,'' \textit{Energies}, vol.~15, no.~14, p.~5095, 2022.
- [ ] `ref30`: S. Murugan, S. Simon, K. Venkatesh, and N. K. Sharma, ``An efficient approach for power transformer differential protection using energy feature tracking,'' \textit{IEEE Trans.\ Power Del.}, vol.~32, no.~4, pp.~1850--1859, 2017.
- [ ] `ref31`: K. Hegazy and M. M. A. Salama, ``Advanced differential protection scheme for power transformers based on wavelet packet transform,'' \textit{IEEE Trans.\ Power Del.}, vol.~35, no.~5, pp.~2345--2356, 2020.
- [ ] `ref32`: B. Kasztenny and E. Rosolowski, ``Adaptive neural network-based protection of power transformers,'' \textit{Electr.\ Power Syst.\ Res.}, vol.~155, pp.~368--379, 2018.
- [ ] `ref33`: Z. Gajic, I. Brnivic, and R. Gojko, ``Differential protection of power transformers using ICT and smart processing,'' \textit{Int.\ J.\ Electr.\ Power Energy Syst.}, vol.~110, pp.~582--592, 2019.
- [ ] `ref34`: D. R. Oliveira, A. S. Bretas, and L. U. Iurinic, ``Transformers differential protection using independent component analysis,'' \textit{IEEE Trans.\ Power Del.}, vol.~34, no.~2, pp.~738--747, 2019.
- [ ] `ref35`: A. Hooshyar, M. A. Azzouz, and E. F. El-Saadany, ``Transformer differential protection based on GARCH modelling of differential current,'' \textit{IEEE Trans.\ Power Del.}, vol.~31, no.~1, pp.~127--136, 2016.
- [ ] `ref36`: Y. C. Kang, B. E. Lee, and S. H. Kang, ``A CT saturation detection algorithm using the secondary current third-derivative function,'' \textit{IEEE Trans.\ Power Del.}, vol.~26, no.~4, pp.~2863--2871, 2011.
- [ ] `ref37`: X. Lin, P. Liu, and O. P. Malik, ``Studies for identification of the inrush based on improved correlation algorithm,'' \textit{IEEE Trans.\ Power Del.}, vol.~17, no.~4, pp.~901--907, 2002.

Checklist per entry: exists (publisher/IEEE Xplore/DOI), authors and title exactly, venue, year, volume/pages, supports the sentence it is cited for.