#!/usr/bin/env python3
# -*- coding: latin-1 -*-

import sys, getopt
import argparse
import pdb
import glob
from ROOT import PyConfig
PyConfig.IgnoreCommandLineOptions = True  # Else, passing in the "-h" flag causes crazyness.
import numpy as np
import collections
import subprocess
import os, datetime
import re

from ROOT import TFile,TChain,TGraph

#from matplotlib import pyplot as plt

# globals
IntSpec = None
mass = None
frac = None
ipath = None
Volume = None
Material = None

import ROOT
import json
import ast
# Shared fiducial-box / Edep code (bkgdrun/j4bg_edep.py). EC 01-Jan-2027
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import j4bg_edep as edep
ROOT.gInterpreter.Declare(r'''
#include <string>
#include <algorithm>
#include <cctype>
#include "ROOT/RVec.hxx"

inline bool contains_ci(std::string s, const std::string &needle_lower) {
   // drop everything after the first NUL (fixed-size char[] branches)
   const auto z = s.find('\0');
   if (z != std::string::npos) s.resize(z);
   std::transform(s.begin(), s.end(), s.begin(),
                  [](unsigned char c){ return std::tolower(c); });
   return s.find(needle_lower) != std::string::npos;
}

inline bool contains_ci(const ROOT::VecOps::RVec<char> &v, const std::string &needle_lower) {
   return contains_ci(std::string(v.begin(), v.end()), needle_lower);
}

// an MCTTree with 0 entries has a 1-byte MCProcess/C leaf, which RDataFrame types as a single Char_t. EC 01-Jan-2027
inline bool contains_ci(char c, const std::string &needle_lower) {
   return contains_ci(std::string(1, c), needle_lower);
}
''')

def create_parser():
    parser = argparse.ArgumentParser(description="Making JSON is really annoying")
    parser.add_argument("-i", "--ifilepath", required=True, help="input file path")
    parser.add_argument("-c", "--conc", required=True, help="particle concentration in BqPercc")
    parser.add_argument("-f", "--fhicl", required=True, help="fhicl and maked the file")
#    parser.add_argument("-m", "--mass", default=10, help="mass of the volume")
    parser.add_argument("-s", "--spectrum", help="Production spectrum file")
    parser.add_argument("-g", "--ngood", type=int, default=0,
                        help="number of generated primaries (sum of RadioGen 'of them in desired volume' log lines). "
                             "Needed when the sim used KeepParticlesInVolumes, which drops primaries that never reach the LAr.")
    return parser.parse_args()


def volmass_from_log(logfile, volume, material):
    """EC 30-Dec-2026. Sum the larg4Main per-logical-volume lines
       'Element: VolMass: <vol> [<mat>], Weight [tonne]: <m>. Density [g/cm3]: <rho>'
    over the volumes RadioGen would use: Volume is a substring of the volume name
    (RadioGen uses find()) and Material regex-matches the material name.
    Returns (mass_tonne, density, [volume names]); (0, 0, []) if the log has no VolMass lines."""
    pat = re.compile(r"Element: VolMass: (\S+) \[(\S+)\], Weight \[tonne\]: ([0-9.eE+-]+)\. Density \[g/cm3\]: ([0-9.eE+-]+)")
    mass, dens, names = 0., 0., []
    with open(logfile) as fin:
        for line in fin:
            m = pat.search(line)
            if not m:
                continue
            vname, mname, t, rho = m.group(1), m.group(2), float(m.group(3)), float(m.group(4))
            vok = (volume in ("", "NA")) or (volume in vname)
            try:
                mok = re.fullmatch(material, mname) is not None
            except re.error:
                mok = material == mname
            if vok and mok:
                mass += t; dens = rho; names.append(vname)
    return mass, dens, names

def runOne(fcl):

    import datetime, time
    
    date          = datetime.datetime.utcnow().strftime("%d-%B-%Y-%s")
    outdir        = os.getcwd() + "/lar-tmp-out/"
    txt_file      = 'oneshot_'  + date + ".out"
    art_root_file = 'oneshot_'  + date + '.root'

    if not os.path.exists(fcl):
        print(fcl + " does not exist")
        sys.exit(2)


   # Check if the RadioGen module has the material/volume, etc, we actually used for this dataset.
    if not os.path.exists(outdir):
        os.makedirs(outdir)

    dum = subprocess.Popen(('cp  ' + fcl + ' ' + outdir).split())
    dum.wait()
    fclnew   = fcl.split("/")[-1]
    fclnewcp = fclnew.split(".")[0]+"_cp.fcl"
    dum      = subprocess.Popen(('cp  ' + fcl + ' ' + outdir+fclnewcp).split())
    dum.wait()

    cmd_lar = 'cd ' + outdir
    cmd_lar += '; lar -c ' + fclnewcp + ' -n 1 -o ' + art_root_file
    cmd_lar += ' >& ' + txt_file
    cmd_lar += '; cd ' + os.getcwd()

    # Now edit the fclnewcp to turn on the art-root-file-writing line and ...
    # Check that the sam_metadata confirms that our art-root file goes with the ana-root files w our TTrees in them.
    file2 = open(outdir+fclnewcp,"r+")
    Volume = Nuclide = Material = "NA"

    with open(outdir+fclnewcp) as infile:
        for line in infile:
            if re.match(r"^\s*Nuclide\s*:", line) and not "#" in line:  # only the RadioGen key (not e.g. KeepParticlesInVolumes)
                Nuclide = line.split("\n")[0].replace("[","").replace("]","").replace("\"","").replace(" ","").split(":")[-1]
                if "," in Nuclide: # used an array of Nuclides for multiple boxes. Keep just first one.
                    Nuclide = Nuclide.split(",")[0]
            if re.match(r"^\s*Material\s*:", line) and not "#" in line:  # only the RadioGen key (not e.g. KeepParticlesInVolumes)
                Material = line.split("\n")[0].replace("[","").replace("]","").replace("\"","").replace(" ","").split(":")[-1]
                if "," in Material: # used an array of Materials for multiple boxes. Keep just first one.
                    Material = Material.split(",")[0]
            if re.match(r"^\s*Volume\s*:", line) and not "#" in line:  # only the RadioGen key (not e.g. KeepParticlesInVolumes)
                Volume = line.split("\n")[0].replace("[","").replace("]","").replace("\"","").replace(" ","").split(":")[-1]
                if "," in Volume: # used an array of Volumes for multiple boxes. Keep just first one.
                    Volume = Volume.split(",")[0]
            if "stream1" in line and "#" and "out1" in line:
                line = line.strip("#")
            if "end_paths" in line and not "stream1" in line:
                line = "#" + line
            if "end_paths" in line and "stream1" in line:
                line = line.strip("#")

            file2.write(line)

    file2.close()
    print ()
    print ("Nuclide/Material/Volume from OneEvent run is: " + Nuclide + "/" + Material +"/" + Volume + ". Check that these are what you used for simulation runs." )
    print ("Chkpoint, fcl file edited. Running lar now. Expect a ~6m wait.")


   # Popren(cd outdir; lar) to run one larsoft event and create the output
    p = subprocess.Popen(cmd_lar, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=True) # last command needed for 2 commands, which requires to not do cmd.split()
    while p.poll() == None:
        print("sleeping 30 sec before checking in again for completion of our lar job ....")
        time.sleep(30)
    (results, errors) = p.communicate()

    if errors.decode() == '':
        pass
    else:
        print ('lar failed: ' + str(errors))
        exit(2)
    print ("Chkpoint, lar has run.")


    return_sam = subprocess.check_output(["sam_metadata_dumper",outdir+art_root_file], stderr=subprocess.STDOUT)  
    print ("Chkpoint, Called sam_metadata_dumper ")
    time.sleep(2)


   # go grab and parse out.txt and look for mass and use the art-root file for sam -- not the way it's done here till now.
    mass = 0.
    density = 0.
    with open(outdir+txt_file) as infile:
        for line in infile:

            if "Element" in line and "Weight" in line and Volume.lower().replace("vol","").replace("box","").replace("fshell","shell").replace("log","").replace("radiorockshell","radiorock") in line.lower():
                density = float(line.split(" ")[-1].split("\n")[0])
                mass =   float(line.split(" ")[-4][:-1])
                print("Adding mass for Volume " + Volume + ": " + str(mass) )
                break;
            elif "Element" in line and "Weight" in line and Material.lower().replace("fsteel","steel") in line.lower() and "NA" in Volume: # This means I don't have a Volume name
                density = float(line.split(" ")[-1].split("\n")[0])
                mass =   float(line.split(" ")[-4][:-1])
                print("Adding mass for Material/Volume " + Material + "/" + line.split(" ")[1] + ": " + str(mass) )
                break;

    # EC 30-Dec-2026: prefer the exact per-volume masses (larg4Main "Element: VolMass:" lines).
    vm_mass, vm_dens, vm_names = volmass_from_log(outdir+txt_file, Volume, Material)
    if vm_mass > 0:
        print("VolMass: Volume=%s Material=%s -> %s : %.4g tonnes (enclosure-level value was %s)" % (Volume, Material, vm_names, vm_mass, mass))
        mass, density = vm_mass, vm_dens
    print ("Chkpoint, grep'd out the mass. It is " + str(mass) + " tonnes.")

 #   if  mass==0:
 #       print ("mass is 0. It's likely you don't have a properly set up larsoft envt. Ask Eric how to fix this... Or ...")
 #       print("Meanwhile, you may try to re-run, adding '-m mass_in_gms' to use for now rather than value faithfully used at simulation time.")
 #       exit(2) 

    return_conf = subprocess.check_output(["config_dumper",outdir+art_root_file], stderr=subprocess.STDOUT)  
    print ("Chkpoint, Called config_dumper " )
    time.sleep(2)

    return return_sam,return_conf,mass,density,Volume,Material

def dotfordash(d):
    new = {}
    for k, v in iter(d.items()):
        if isinstance(v, dict):
            v = dotfordash(v)
        new[k.replace('.', '-')] = v
    return new

def wrapwords(strin):
    
    rc = strin.split("\n\n")[1:-1]  # peel off header and trailer of config_dumper output.
    # Now go put double quotes around all the Keys, so Json/python knows they are keys, not some undefined variable.
    for line in range(len(rc)):
        wc = rc[line].split(" ")
        for word in range(len(wc)):
            loc = wc[word].find(":") 
            if loc != -1:
                wc[word] = wc[word].replace(':','"')
                wc[word] = '"' + wc[word] + ':'

        rc[line] = (" ").join(wc)
    strout = (" ").join(rc)

    # Now go fix sundry extra/missing line-returns, commas, etc from config_dumper
    strout = strout.replace("\n",",")
    strout = strout.replace("]","],")
    strout = strout.replace("}","},")
    strout = strout.replace("[,","[")
    strout = strout.replace("{,","{")
    strout = strout.replace(",,",",")
    # python needs Capital bools
    strout = strout.replace("false","False")
    strout = strout.replace("true","True")
    # mongodb complains about keys with "." in them.
    strout = strout.replace('.root":','-dot-root":')
    
    # The braces make it look, finally, like a dictionary.
    strout = "{" + strout + "}"

    idx = strout.index('"largana"')
    truncated = strout[:idx].rstrip().rstrip(',') + '}'
    strout = ast.literal_eval(truncated)
    print (f"strout is {strout}")
    return strout

def bqpercc_to_ppb(bqpercc, rho, isotope):
    spec_act = {"U238": 1.244e4, "Th232": 4.06e3, "K40": 2.65e5, "Co60": 4.187e13}  # Bq/g of the isotope
    return bqpercc * 1e9 / (spec_act[isotope] * rho)


def main(argv):
    import json
    
    try:
        opts, args = getopt.getopt(argv,"hi:c:f:s",["ifilepath=","conc=","frac[ppb]=","ispec[1/sec/ppb/gm]="])
    except getopt.GetoptError:
        print ('j4bgexp.py -i <ifilepath-wildcarded-in-quotes> -c <ppb> -f <fcl> [-s <int_persec_perppb_pergm>] [-m <mass_volume_gm>]')
        sys.exit(2)

#    cnt = 0
#    for opt, arg in opts:
#        if opt in ("-h","--help"):
#            print ('j4bgexp.py -i <ifilepath-wildcarded-in-quotes>  -c <ppb> -f <fhicl-file> [-s <spec-tgraph>]')
#            print ('e.g.: python j4bgexp.py  -i "/people/muns597/dune/run/Layer1_Th232/cneut_CryoLayer1_Th232_rn2    00cmv3_*/" -f "/path/to/fcl_used_to_make_sample.fcl" -c 235 ')
#            sys.exit()
#        elif opt in ("-i", "--ipath"):
#            ipath = str(arg)
#            cnt+=1
#        elif opt in ("-f", "--fhiclfile"):
#            fhiclfile = str(arg)
#            cnt+=1
#        elif opt in ("-c", "--conc"):
#            frac = float(arg)
#            cnt+=1
#        elif opt in ("-s", "--tgraph"):
#            IntSpec = str(arg)
#            cnt+=1
#        elif opt in ("-m", "--mass"):
 #           mass = float(arg)
 #           cnt+=1

#    if cnt<3 or cnt>5:
#        print ('j4bgexp.py needs at least -i, -c, -f flags with values.')
#        sys.exit()

    os.system("clear")

    args      = create_parser()
    ipath     = str  (args.ifilepath)
    fhiclfile = str  (args.fhicl    )
    frac      = float(args.conc     ) 
    IntSpec   = str  (args.spectrum )
#    mass      = float(args.mass     )

#    return_sam,return_conf,mass2,Volume,Material,Nuclide = runOne(fhiclfile)
    return_sam,return_conf,mass2,density,Volume,Material = runOne(fhiclfile)

    print("ipath1 = %s" % ipath)

    ipath += "*-hist*.root"
 
    print("ipath1 = %s" % ipath)

    print("filelist = %s" % glob.glob(ipath))

    filelist = glob.glob(ipath)


#    ifile = TFile(ipath)

#    ch2 = ifile.Get('largana/MCTTree') #TChain("largana/MCTTree")
    ch2 = TChain("largana/MCTTree")
#    if  not filelist or not len(filelist):
#        print("The-root file(s) we need from which to grab TTree does not exist. Please fix this problem.")
#        exit 
#
    for fn in filelist:
        tfn = TFile(fn)
        Nent = tfn.largana.Get("MCTTree").GetEntries()
        print("Entries in " + fn + ": " + str(Nent) )
        ch2.AddFile(fn)


    Ntot = ch2.GetEntries()
    print ("Total entries: " + str(Ntot))
    Ngood = 0
    Ncaps = 0
    Nspectrum = np.array([])

    NcapsInd = 0

    Nspectrum = np.array([])
    NspectrumInd = np.array([])
    parentCntDict = {}
    parentEnDict = {}

    ent2 = 0
    ent = 0
    # Fiducial boxes come from the hist files (largana/FidBoxes, set once in the sim fcl). EC 01-Jan-2027
    boxes = edep.read_fidboxes(filelist)
    print("fiducial boxes:", boxes)
    locCap = []
    evt = 12E12

    df = ROOT.RDataFrame(ch2)
#    ROOT.RDF.Experimental.AddProgressBar(df)   # replaces the manual "On entry ..." printout


    # ---- primary gammas -----------------------------------------------------
    d_good = df.Filter('MCPdg == 22 && contains_ci(MCProcess, "primary")', "primary n")

    # ---- capture gammas in LAr, inside fiducial volume ------------------------
    # e+- made by gammas: Compton ("compt"), photoelectric ("phot"), pair production ("conv").
    # Only present if the sim fcl has services.ParticleListAction.keepEMShowerDaughters: true.
    # MCMomentum[3] is total energy [GeV]; cut and sum on kinetic energy. EC 30-Dec-2026
    d_caps = (df.Define("eKE", "(MCMomentum[3] - 0.000510999)*1000.")
                .Filter('(MCPdg == 11 || MCPdg == -11) && (contains_ci(MCProcess, "compt") || contains_ci(MCProcess, "conv") || contains_ci(MCProcess, "phot")) '
                        '&& contains_ci(MCMaterial, "lar") && eKE > 0.5', "gamma-made e+- in LAr, KE>0.5 MeV")
              .Define("capX", "MCOrigin[0]")
              .Define("capY", "MCOrigin[1]")
              .Define("capZ", "MCOrigin[2]")
              .Define("capE", "eKE"))   # MeV, kinetic
    
    # ---- book everything, then run the event loop ONCE -----------------------
    nGood = d_good.Count()
    nCaps = d_caps.Count()
    cols  = d_caps.AsNumpy(["capX", "capY", "capZ", "capE", "MCParentID", "MCEvt"])

    Ngood = nGood.GetValue()
    if args.ngood:
        print("Primary gammas in MCTTree: %d; using --ngood %d from the RadioGen log instead" % (Ngood, args.ngood))
        Ngood = args.ngood
    Ncaps = nCaps.GetValue()

    capX = np.asarray(cols["capX"], dtype=float)
    capY = np.asarray(cols["capY"], dtype=float)
    capZ = np.asarray(cols["capZ"], dtype=float)
    capE = np.asarray(cols["capE"], dtype=float)
    capEvt = np.asarray(cols["MCEvt"]).astype(np.int64)
    capPar = np.asarray(cols["MCParentID"]).astype(np.int64)

    def eKE_groups(mask):
        """Per-(event, parent) energy sums of the selected particles inside a box == the old parentEnDict flush."""
        if not mask.any():
            return np.array([])
        keys = np.stack([capEvt[mask], capPar[mask]], axis=1)
        _, inv = np.unique(keys, axis=0, return_inverse=True)
        return np.bincount(inv, weights=capE[mask])

    print("Ngood   =", Ngood)
    print("Ncaps (in LAr, before the box cut) =", Ncaps)
    df.Report().Print()      # nice cut-flow summary for free

    # Energy deposited per primary, for each fiducial box (LArG4Ana EdepTree). EC 01-Jan-2027
    edep_box, edep_all = edep.edep_results(filelist, boxes)



    mydict = collections.OrderedDict()
    mydict["timestamp_utc"] = datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    mydict["host"] = os.uname()

    mydict["nentries"] = Ntot
    mydict["nprimaries"] = Ngood
    mydict["fidBoxName"] = None       # set per box below
    mydict["fiducialVolume"] = None

    print ("At the shoving return_sam into dict stage")

    # eval() will turn our sam json-understood text into a dictionary.
    try:
        # Sometimes this fails due apparently to a warning bolted on by sam_metadata_dumper about SIM-IDEs
        print (f"return_sam type " + str(type(return_sam)) + " for meta data: {return_sam} ")
        mydict["sam_metadata"] = json.loads(return_sam)

    except:
        try:
            mydict["sam_metadata"] = json.loads(str(return_sam).replace("\\n","").replace("\'","").split("available")[1])
        except:
            mydict["sam_metadata"] = "NULL"

    # mongodb complains about keys with "." in them.
    # Must now wrap all words in the config_metadata that hold a ":" with double quotes. Other formatting too. Only then can it be dicted.

    return_conf_fmt = wrapwords(return_conf.decode())
    print (f"type of return_conf_fmt: {type(return_conf_fmt)}")
    print (f"return_conf_fmt: {return_conf_fmt}")
    mydict["config_metadata"] = return_conf_fmt

    # Let's go grab up the gamma decay info
    # look in 0th file path for gdml directory which should hold our sub-directory w root file with the TGraph that was used.
    try:
        f = TFile(IntSpec)
        IntSpec = f.Gammas.Integral() * 10. # y is dN/dE [gammas/(keV s g ppb)]/10, x in keV (make_gamma_spectra.py), same convention as the Neutrons TGraphs
        print ("Integrated spectrum is discovered and over-ridden: " + str(IntSpec) + " [1/ppb/sec/gm]")
    except:
        print ("TGraph spectrum used at sim time could not be found. ")
        print("You may try to re-run, adding '-s /path/to/ROOTFile-with-TGraph.root' to point to the spectrum used at simulation time.")
        pass

#    return_sam = return_sam.decode()
#    return_sam = return_sam.replace('.root":','-dot-root":')
#    return_sam = return_sam.replace('art.','art-')
#    return_sam = return_sam.replace('application.','application-')

    mydict["sam_metadata"] = dotfordash(mydict["sam_metadata"])
    cngkeys = str( mydict["config_metadata"]["cGammaGen"].keys())

    if "Volume" in cngkeys:
        mydict["volume"] = mydict["config_metadata"]["cGammaGen"]["Volume"][0] 

    if "Nuclide" in cngkeys:
        tmpnuc = mydict["config_metadata"]["cGammaGen"]["Nuclide"][0] 
        ## re-order the string, per Sagar
        tmpnucbits = tmpnuc.split("_")
        radn = earlylate = total = leftover = ""
        for bit in tmpnucbits:
            if "Th" == bit or "U" == bit:
                radn = bit + "_"
            elif "early" in bit.lower() or "late" in bit.lower():
                earlylate = bit + "_"
            elif "total" in bit.lower():
                total = bit + "_"
            else:
                leftover += (bit + "_")
        tmpnuc2 = radn + earlylate + total #+ leftover 
        mydict["nuclide"] = tmpnuc2[:-1]  # drop final "_"
        if mydict["nuclide"] == '':
            mydict["nuclide"] = tmpnuc

        if "232Th" in tmpnuc or tmpnuc.startswith("Th"):
            mydict["nuclide"] = "Th232"
        elif "238U" in tmpnuc:
            mydict["nuclide"] = "U238"
        elif "40K" in tmpnuc:
            mydict["nuclide"] = "K40"
        elif "60Co" in tmpnuc:
            mydict["nuclide"] = "Co60"
        elif "early" in tmpnuc.lower():
            mydict["nuclide"] = "U238"
        elif "late" in tmpnuc.lower():
            mydict["nuclide"] = "Ra226"


    print ("Integrated spectrum is: " + str(IntSpec) + " [1/ppb/sec/gm]")
    print ("mass is: " + str(mass2) + " [tonne]")
    print ("frac is: " + str(frac) + " [BqPersec]")

    # Need it in ppb for normalizing IntSpec    
    frac =  bqpercc_to_ppb(frac, density, mydict["nuclide"])
    print ("frac for this nuclide and for this material is: " + str(frac) + " [ppb]")    

    print("Ngood: " + str(Ngood))
    tsim = Ngood/mass2/1.E6/frac/IntSpec # 1E6 to convert to gms
    print ("tsim is thus: " + str(tsim) + " [sec]")

    mydict["simfilepath0"] = filelist[0]
    mydict["primary"] = "gammas"
    mydict["massMaterial_gm"] = mass2*1.0E6
    mydict["IntegratedSpectrum_invgm_ppb_sec"] = IntSpec
    mydict["frac_ppb"] = frac
    mydict["simtime_sec"] = tsim
    mydict["volume"] = Volume
    mydict["material"] = Material
    mydict["edep_LAr"] = edep_all["edep_LAr"]          # Edep per primary, all sensitive LAr, no box
    mydict["n_edep_LAr"] = edep_all["n_edep_LAr"]

    # One JSON per fiducial box; everything above is the same in each. EC 01-Jan-2027
    prefix = 'bgdexp'
    sample = Volume+"-"+Material
    for box in boxes:
        m = edep.in_box(capX, capY, capZ, box)
        NspectrumInd = eKE_groups(m)
        NcapsInd = len(NspectrumInd)
        tcapinv = NcapsInd/tsim
        e = edep.loc_edges(box)
        hloc = (np.histogramdd(np.stack([capX[m], capY[m], capZ[m]], axis=1), bins=e)[0] if m.any()
                else np.zeros([len(x) - 1 for x in e]))
        eb = edep_box[box["name"]]
        d = collections.OrderedDict(mydict)
        d["fidBoxName"] = box["name"]
        d["fiducialVolume"] = edep.fiducial_json(box)
        d["fiducialMass_kg"] = edep.fiducial_mass_kg(box)   # LAr mass in the box (information only)
        d["hits"] = eb["edep_fid"]                    # Edep in the box per primary: what bgexplorer plots
        d["n_edep_fid"] = eb["n_edep_fid"]
        d["n_edep_fid_above_10MeV"] = eb["n_edep_fid_above_10MeV"]
        d["edep_location"] = eb["edep_location"]      # energy-weighted, 30x30x300 cm
        d["hits_eKE"] = edep.hist_json(np.histogram(NspectrumInd, bins=edep.EBINS)[0])   # the old "hits"
        d["location"] = edep.location_json(hloc, e)   # the old "location"
        d["ncaptures"] = NcapsInd                     # entries of hits_eKE
        d["ncaptime_invsec"] = tcapinv
        print("[%s] hits_eKE entries %d (%.4g /s), edep_fid entries %d" % (box["name"], NcapsInd, tcapinv, eb["n_edep_fid"]))
        fjout = prefix+'_'+sample+'_'+ d["nuclide"] +'_'+ box["name"] +'.json'
        with open(fjout, 'w') as fp:
            json.dump(d, fp)
        print ("Created file " + fjout + ".")

if __name__ == "__main__":

 #   print ('Number of arguments:', len(sys.argv), 'arguments.')
 #   print ('Argument List:', str(sys.argv))

    main(sys.argv[1:])
