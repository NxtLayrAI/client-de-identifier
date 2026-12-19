"""Pseudonym pools and a rough first-name gender lookup.

Pseudonyms are matched to the real name's gender where we can guess it, so
documents Claude writes ("he", "she") stay consistent once real names go back in.
Surnames are picked to be uncommon as ordinary English words, so swapping them
back later doesn't hit unrelated text.
"""

MALE_FIRST = """
Aaron Adrian Alan Albert Alexander Alistair Andrew Angus Anthony Archie Arthur
Barry Ben Benjamin Bernard Blake Bradley Brendan Brett Brian Bruce Callum Cameron
Campbell Carl Charles Christopher Clifford Clinton Colin Craig Dale Damian Daniel
Darren David Dean Declan Dennis Derek Dominic Donald Douglas Duncan Edward Elliot
Ethan Euan Felix Fergus Finley Francis Fraser Gavin Geoffrey George Gerard Gilbert
Glen Gordon Graham Grant Gregory Hamish Harold Harvey Henry Hugh Ian Isaac Jacob
James Jason Jeffrey Jeremy Joel Jonathan Joseph Julian Justin Keith Kenneth Kevin
Kieran Lachlan Lawrence Leonard Lewis Liam Lincoln Luke Malcolm Marcus Martin
Matthew Maxwell Michael Mitchell Murray Nathan Neil Nicholas Nigel Noel Oliver
Oscar Owen Patrick Paul Peter Philip Quentin Raymond Reginald Richard Robert Roger
Ronald Ross Rupert Russell Samuel Scott Sebastian Shaun Simon Stanley Stephen
Stuart Terence Thomas Timothy Toby Trevor Vincent Wallace Walter Warren Wayne
William
""".split()

FEMALE_FIRST = """
Abigail Adele Alice Alison Amanda Amelia Andrea Angela Anna Annette Audrey Barbara
Beatrice Belinda Beverley Brenda Bridget Caroline Catherine Charlotte Christine
Claire Colleen Deborah Denise Diane Dorothy Eleanor Elizabeth Ellen Eloise Emily
Emma Erin Evelyn Felicity Fiona Frances Gabrielle Georgia Gillian Gwen Hannah
Harriet Heather Helen Imogen Irene Isabel Jacqueline Janet Janice Jennifer Jessica
Joanne Josephine Judith Julia Karen Kate Katherine Kathleen Kirsten Laura Lauren
Leanne Lillian Linda Lorraine Louise Lucy Lydia Madeleine Margaret Maria Marian
Maureen Megan Melanie Melissa Michelle Miriam Monica Nadine Naomi Natalie Nicole
Olivia Pamela Patricia Pauline Penelope Philippa Phoebe Rachel Rebecca Rhonda
Rosalind Ruth Sandra Sarah Sharon Sheila Sophie Stephanie Susan Tamara Teresa
Tessa Valerie Vanessa Vivienne Wendy Yvonne Zoe
""".split()

NEUTRAL_FIRST = """
Alex Ashley Bailey Casey Charlie Dana Darcy Drew Eden Emerson Finn Frankie Harper
Hayden Jamie Jesse Jordan Kendall Kerry Lee Leslie Logan Morgan Parker Peyton
Quinn Reese Riley Robin Rowan Sam Shannon Sidney Skyler Tatum Taylor
""".split()

SURNAMES = """
Abernethy Ainsworth Aldridge Allenby Ashworth Atherton Bancroft Barrett Beaumont
Bellamy Blackwood Blakeley Bramwell Brennan Buckley Calloway Carmichael Chadwick
Chamberlain Chesterton Clifton Colquhoun Corbett Crawley Cunningham Dalgleish
Darlington Davenport Delaney Donnelly Drummond Eastwood Ellsworth Everett
Fairbairn Faulkner Fenwick Fitzgerald Fletcher Forsyth Gallagher Garrick Gilmore
Gladstone Goodwin Greenaway Hadley Halloran Hambleton Hargreaves Harrington
Hartley Hathaway Hawthorne Hennessy Holloway Huntley Iredale Jamieson Kavanagh
Kendrick Kingsley Kirkland Lancaster Langford Lawford Leclerc Lindqvist Livingstone
Lockhart Lowther MacAllister Macintyre Mallory Marchetti Merriweather Montague
Moorcroft Mortimer Mulholland Nettleton Northcott Oakley Ogilvie Pemberton
Pendleton Penrose Prendergast Quinlan Radcliffe Rathbone Ravenscroft Redfern
Rockwell Rowntree Rutherford Salisbury Seddon Sheridan Somerville Stanhope
Sutcliffe Tennant Thackeray Thornbury Tremayne Underwood Vickery Wainwright
Waverley Westbrook Whitcombe Whitfield Wilberforce Winterbourne Woodhouse
Wyndham Yardley Yorke
Ackroyd Addington Alderton Appleby Arkwright Ashcombe Aylesbury Babington Barrowman
Baskerville Bickerstaff Birkenshaw Blanchard Bradshaw Braithwaite Brocklehurst
Bromfield Burnside Caldecott Cartwright Castleton Cavendish Chilcott Cholmondeley
Claybourne Coddington Copperfield Cotterill Cranfield Creighton Crowther Dalrymple
Devereux Dewhurst Dinsdale Dunmore Easterbrook Eddington Edgeworth Elphinstone
Entwistle Fanshawe Farnsworth Featherstone Fothergill Framlingham Galbraith
Gainsborough Garside Glanville Grantham Greenhalgh Grimshaw Haddington Halliwell
Hambledon Harcourt Hardcastle Haversham Hazelwood Heatherton Hetherington
Higginbotham Hollingworth Honeywell Ingleby Inglewood Kettering Kilbride Kinnear
Ladbrook Lambourne Lascelles Leadbetter Linfield Lockwood Lonsdale Loxley Maddock
Mainwaring Makepeace Marchmont Marlborough Mayhew Meriton Middlemiss Musgrave
Netherby Newcombe Norbury Oakenfold Ollerton Ormerod Osgood Padgett Pargeter
Pennington Pettigrew Pickering Postlethwaite Priestley Quarmby Ramsbottom Rawlinson
Ridgeway Rotherham Rushworth Sandringham Satterthwaite Scarborough Shackleton
Sherbourne Silverwood Skelton Standish Stapleton Stockdale Summerfield Tattersall
Templeton Thistlewood Thorogood Throckmorton Tillotson Trevelyan Twelvetrees
Uppington Wadsworth Walsingham Warburton Wetherby Whitlock Whittaker Wickham
Willoughby Winstanley Wolstenholme Worthington Wycliffe
""".split()
SURNAMES = list(dict.fromkeys(SURNAMES))

# Made-up surnames for when every one above is in use, so two clients never
# end up with the same stand-in surname.
SPARE_SURNAMES = [a + b for a in ("Alder", "Ash", "Birch", "Bram", "Clay", "Elm", "Fern", "Glen", "Hazel",
                                  "Holm", "Kings", "Lang", "Marsh", "North", "Rowan", "Stan", "Thorn",
                                  "West", "Whit", "Wren")
                  for b in ("bourne", "bury", "combe", "croft", "dale", "field", "ford", "hurst", "leigh",
                            "mere", "stead", "thorpe", "wick", "worth")]
SPARE_SURNAMES = [n for n in SPARE_SURNAMES if n not in SURNAMES]

# Common first names used only to guess gender of the real name.
_MALE_HINTS = set(n.lower() for n in MALE_FIRST) | set("""
adam alan allan ben bill bob brad brett chris colin dan dave des doug ed eddie
frank fred gary geoff glenn graeme greg harry jack jake jim jimmy joe john johnny
josh keith ken kev kurt lee len mark matt max mick mike neville nick norm pat
pete phil ray rick rob ron russ shane shayne sean steve terry tim todd tom tony
troy vic wes will zac zach
""".split())

_FEMALE_HINTS = set(n.lower() for n in FEMALE_FIRST) | set("""
amy ann anne bec bel beth candice carol cath cheryl chloe dawn deb di donna ella
gemma grace jan jane jen jenny jess jill jo joan joy judy julie kath kay kelly
kim kylie lisa liz lyn lynette mandy mary meg mel nat pam pat penny ros rose
sally sam sandy sharon shelley simone sue tanya tina toni tracey trish vicki
""".split())

# More first names, so people the name model misses are still found
# (e.g. "Amber Andrews" as the second client on an SoA).
_MALE_HINTS |= set("""
aidan aiden alfie alfred alastair alec ali allen alvin ambrose andre andy angelo
anton antonio archibald arnold ash austin barney bart basil beau benny bernie
bert billy blair bobby boyd bradford brayden brendon brodie brody brock bryce
byron caleb calvin carlos carter cecil chad chadwick charley chester clarence
claude clay clayton clem cliff clive cody cole connor conor cooper corey cory
curtis cyril dallas dalton damien damon danny darcy darrel darrell darryl daryl
dave davey denis desmond dion dirk dom don donnie dougal dougie dylan earl eddy
edgar edmund edwin eli elijah elliott elton emil emmett eric ernest ernie errol
evan everett ewan ezra fabian floyd forrest frankie franklin freddie frederick
gabriel garry garth gene gerald gerry gideon giles glenn gordie graeme gus guy
hal hank harley harrison hayden heath hector herbert herb hudson humphrey hunter
ivan jackson jai jared jarrod jarryd jasper jay jed jeff jerome jerry jesse jethro
jimmie joey johnathon jon jonah jono jordan josiah jude kane karl keiran kelvin
ken kenny kent kirk kris kyle lance larry laurence leigh leo leon leroy les lester
levi lindsay lionel lloyd logan lou louis lucas luca luis lyle mack marc mario
marshall marty mason mathew maurice mervyn micheal mickey miles milton mitch
monty morgan morris nate ned nelson nev nicholas nicky noah norman ollie orlando
oswald ozzie percy perry phillip pierce preston quinn ralph randall randy reece
reg reid rex rhys ricky riley robbie roberto rod rodney rohan roland ronnie
rory roy ruben rufus ryan sid sidney spencer stan stefan sterling steven stewart
syd tanner taylor ted teddy terrance theo theodore tobias tommy travis tristan
tyler tyson val vaughan vern vernon victor wade wally walt ward wesley wilbur
wilfred willie willis xavier zachary zane
""".split())

_FEMALE_HINTS |= set("""
abbey abby ada adelaide adriana agnes aileen aimee alana alexandra alexis alicia
alisha alyssa amber anastasia angelina angie anita annabel annabelle annie
ariana ashleigh astrid aurora ava bella bernadette beryl bethany betty bianca
billie blanche bonnie brianna brigid britney brittany brooke caitlin callie
cameron camilla cara carla carly carmel carmen carolyn cassandra cassie cecilia
celeste celia chantelle charlene chelsea cherie cheryl chrissie christina
christy cindy clara clare claudia cleo connie constance cora corinne courtney
crystal cynthia daisy dakota danielle daphne darlene dee delia della delwyn
desiree dianne dina dolores dominique doreen doris dot edith edna eileen elaine
eliza ella ellie elise elsie enid erica erika estelle esther ethel eva eve
evie faith fay faye fern flora florence francesca freya gail gaye gemma genevieve
georgina geraldine gina ginny gladys glenda glenys gloria greta gwendolyn hailey
haley hazel heidi henrietta hilary hilda holly hope ida ingrid isabella isla
jackie jade jaime jana janelle janine jasmine jayne jean jeanette jeanne
jemima jenna jenny jill joanna jocelyn jodie jody josie joyce juanita julianne
juliet justine kaitlyn kara karina kasey katie katrina kayla keira kerrie
kimberley kirsty krista kristen kristy lacey lara larissa lea leah leila lena
leonie lesley libby lily lindy lola loretta lorna lorrie louisa lucinda lucille
luisa lyndal lynne mabel mackenzie madison mae maggie mandy marcia margo marguerite
marie marilyn marina marion marjorie marlene martha matilda maxine maya
melinda mercedes meredith mia mikaela mildred millie mina mira molly muriel
myra nancy narelle natasha nell nellie nerida nicola nina noelene noeline nora
norma odette olive opal paige paula pearl peggy petra phyllis polly priscilla
prue prudence queenie raelene raquel rebekah regina renee rhiannon rita roberta
robyn rochelle ronda rosa rosemary rosie roslyn rowena roxanne ruby sabrina
samantha sara sasha savannah scarlett selina serena shana shannon shari sharni
shauna sheree sherry shirley sienna sonia sonya stacey stella summer suzanne
sybil sylvia tahlia tamsin tania tara tegan thelma theresa tiffany tina tracy
trudy una ursula vera veronica vicky violet virginia vivian wanda willow winifred
yasmin yolanda zara
""".split())

# Short names and the full names they're short for. "Tom" and "Thomas" in
# the same file are one person, so they share a stand-in.
NICKNAMES = {
    "tom": "thomas", "tommy": "thomas", "bill": "william", "billy": "william",
    "will": "william", "willie": "william", "liam": "william", "bob": "robert",
    "bobby": "robert", "rob": "robert", "robbie": "robert", "bert": "albert",
    "dick": "richard", "rick": "richard", "ricky": "richard", "rich": "richard",
    "jim": "james", "jimmy": "james", "jamie": "james", "jack": "john",
    "johnny": "john", "jon": "jonathan", "jono": "jonathan", "ted": "edward",
    "ed": "edward", "eddie": "edward", "ned": "edward", "teddy": "edward",
    "mick": "michael", "mike": "michael", "mikey": "michael", "dave": "david",
    "davey": "david", "steve": "stephen", "stevie": "stephen", "chris": "christopher",
    "kit": "christopher", "matt": "matthew", "nick": "nicholas", "nicky": "nicholas",
    "andy": "andrew", "drew": "andrew", "tony": "anthony", "ant": "anthony",
    "pete": "peter", "phil": "philip", "sam": "samuel", "ben": "benjamin",
    "benny": "benjamin", "dan": "daniel", "danny": "daniel", "joe": "joseph",
    "joey": "joseph", "greg": "gregory", "geoff": "geoffrey", "jeff": "jeffrey",
    "ken": "kenneth", "kenny": "kenneth", "ron": "ronald", "ronnie": "ronald",
    "don": "donald", "doug": "douglas", "len": "leonard", "lenny": "leonard",
    "ray": "raymond", "reg": "reginald", "terry": "terence", "tim": "timothy",
    "timmy": "timothy", "alf": "alfred", "fred": "frederick", "freddie": "frederick",
    "harry": "henry", "hal": "henry", "hank": "henry", "charlie": "charles",
    "chas": "charles", "chuck": "charles", "frank": "francis", "fran": "frances",
    "gerry": "gerald", "larry": "lawrence", "laurie": "lawrence", "les": "leslie",
    "mal": "malcolm", "nate": "nathan", "norm": "norman", "pat": "patrick",
    "paddy": "patrick", "russ": "russell", "stan": "stanley", "stu": "stuart",
    "theo": "theodore", "vic": "victor", "wal": "walter", "wally": "walter",
    "walt": "walter", "zac": "zachary", "zach": "zachary", "alex": "alexander",
    "sandy": "alexander", "archie": "archibald", "gus": "angus", "col": "colin",
    "bernie": "bernard", "barney": "bernard", "cliff": "clifford", "des": "desmond",
    "ernie": "ernest", "nev": "neville", "sid": "sidney", "syd": "sydney",
    "kev": "kevin", "mitch": "mitchell", "brad": "bradley", "josh": "joshua",
    "liz": "elizabeth", "beth": "elizabeth", "betty": "elizabeth", "lizzie": "elizabeth",
    "libby": "elizabeth", "eliza": "elizabeth", "bess": "elizabeth", "kate": "katherine",
    "katie": "katherine", "kath": "katherine", "kathy": "katherine", "cath": "catherine",
    "cathy": "catherine", "kat": "katherine", "maggie": "margaret", "meg": "margaret",
    "peggy": "margaret", "marg": "margaret", "madge": "margaret", "jen": "jennifer",
    "jenny": "jennifer", "jess": "jessica", "jessie": "jessica", "sue": "susan",
    "suzie": "susan", "susie": "susan", "pam": "pamela", "deb": "deborah",
    "debbie": "deborah", "debra": "deborah", "barb": "barbara", "babs": "barbara",
    "trish": "patricia", "tricia": "patricia", "patty": "patricia", "nat": "natalie",
    "mel": "melissa", "lissa": "melissa", "chrissie": "christine", "tina": "christina",
    "steph": "stephanie", "vicki": "victoria", "vicky": "victoria", "tori": "victoria",
    "becky": "rebecca", "bec": "rebecca", "becca": "rebecca", "sal": "sally",
    "sally": "sarah", "sadie": "sarah", "mandy": "amanda", "manda": "amanda",
    "abby": "abigail", "abbie": "abigail", "allie": "alison", "ali": "alison",
    "annie": "anne", "nan": "anne", "nancy": "anne", "dot": "dorothy",
    "dottie": "dorothy", "dolly": "dorothy", "di": "diane", "fran": "frances",
    "frankie": "frances", "gail": "abigail", "gill": "gillian", "jill": "gillian",
    "jo": "joanne", "jojo": "joanne", "jackie": "jacqueline", "judy": "judith",
    "jude": "judith", "julie": "julia", "kim": "kimberley", "lou": "louise",
    "lulu": "louise", "lyn": "lynette", "lynn": "lynette", "maddie": "madeleine",
    "maddy": "madeleine", "mags": "margaret", "molly": "mary", "polly": "mary",
    "nell": "eleanor", "ellie": "eleanor", "nora": "eleanor", "penny": "penelope",
    "pip": "philippa", "pippa": "philippa", "ros": "rosalind", "rosie": "rosemary",
    "sam": "samantha", "sammy": "samantha", "tess": "teresa", "tessa": "teresa",
    "terri": "teresa", "val": "valerie", "viv": "vivienne", "wendy": "gwendolyn",
    "trudy": "gertrude", "ginny": "virginia", "bella": "isabella", "izzy": "isabel",
    "issy": "isabel", "millie": "mildred", "milly": "camilla", "lottie": "charlotte",
    "charli": "charlotte", "evie": "evelyn", "georgie": "georgina", "hattie": "harriet",
    "kirsty": "kirsten", "kris": "kristen", "lexi": "alexandra", "sasha": "alexandra",
    "lexie": "alexandra", "rhi": "rhiannon", "shaz": "sharon", "tash": "natasha",
    "tasha": "natasha", "toni": "antonia", "trace": "tracey",
}
# Some short names fit more than one full name; accept any of them.
_NICK_ALT = {"sam": {"samuel", "samantha"}, "alex": {"alexander", "alexandra"},
             "chris": {"christopher", "christine", "christina"}, "fran": {"frances", "francis"},
             "frankie": {"frances", "francis"}, "pat": {"patrick", "patricia"},
             "jo": {"joanne", "joanna", "josephine"}, "kris": {"kristen", "kristy", "christopher"},
             "jackie": {"jacqueline", "jack"}, "cath": {"catherine", "katherine"},
             "kate": {"katherine", "catherine", "kathleen"}, "kath": {"katherine", "kathleen", "catherine"},
             "jen": {"jennifer", "jenna"}, "di": {"diane", "diana", "dianne"},
             "sal": {"sally", "sarah"}, "les": {"leslie", "lesley"}, "liz": {"elizabeth", "eliza"},
             "steph": {"stephanie"}, "ali": {"alison", "alice", "alicia"}, "nat": {"natalie", "natasha"},
             "tony": {"anthony", "antony"}, "phil": {"philip", "phillip"}, "matt": {"matthew", "mathew"},
             "steve": {"stephen", "steven"}, "jon": {"jonathan", "jonathon"}, "lou": {"louise", "louis", "louisa"},
             "jess": {"jessica", "jessie"}, "sid": {"sidney", "sydney"}}


def same_first_name(a: str, b: str) -> bool:
    """True when two first names are the same person's: "Greg"/"Gregory", "Tom"/"Thomas"."""
    a, b = a.lower(), b.lower()
    if a == b:
        return True
    if len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a)):
        return True
    for x, y in ((a, b), (b, a)):
        if NICKNAMES.get(x) == y or y in _NICK_ALT.get(x, ()):
            return True
    return False


# Names that could be either; treated as unknown.
_AMBIGUOUS = {"pat", "sam", "kim", "lee", "jo", "chris", "alex", "jamie", "robin"}


def guess_gender(first_name: str) -> str:
    """Return 'm', 'f' or '?' for a real first name."""
    n = first_name.strip().lower()
    if not n or n in _AMBIGUOUS:
        return "?"
    if n in _MALE_HINTS and n not in _FEMALE_HINTS:
        return "m"
    if n in _FEMALE_HINTS and n not in _MALE_HINTS:
        return "f"
    return "?"


# Never used as stand-ins. The firm's own people come from the allow list the
# user fills in under Settings (see Engine.blocked_stand_ins), so putting the
# real details back never rewrites the adviser's own name in a Claude draft.
NEVER_STAND_IN: set[str] = set()
for _pool in (MALE_FIRST, FEMALE_FIRST, NEUTRAL_FIRST, SURNAMES):
    _pool[:] = [n for n in _pool if n not in NEVER_STAND_IN]


def pool_for(gender: str) -> list[str]:
    return {"m": MALE_FIRST, "f": FEMALE_FIRST}.get(gender, NEUTRAL_FIRST)


# Any first name we recognise; a lone capitalised word the name model flags
# is only treated as a name if it's in here (or has a title before it).
KNOWN_FIRST = _MALE_HINTS | _FEMALE_HINTS | set(n.lower() for n in NEUTRAL_FIRST)

# First names that are also everyday words. Flagged for review, but left
# unticked so "your Will" or "a Grant" aren't swapped by accident.
AMBIGUOUS_WORDS = set("""
rich will grant mark max bill ray joy rob sue pat grace rose dawn faith hope may june
april august robin jack frank chase guy art gene sandy penny holly ivy iris ruby
amber crystal summer autumn sky river glen dale cliff lee kay wes norm des di jo
kim sam mel val cat dean warren lincoln ross stanley carol bob neil will rusty
""".split())


# Surnames that are also everyday words. A lower-case "black" or "young" in a
# document is almost always the ordinary word, so only the capitalised and
# ALL-CAPS forms of these are treated as the client's name.
EVERYDAY_SURNAMES = set("""
black white brown green gray grey gold silver young old long little small short strong wise good best rich
love price church hill wood woods field fields lake rivers stone bell day summer winter spring snow frost rain
north south east west bank banks cash trust sharp law power park lane street ward page post case bond fox wolf
lamb bull bird fish rice berry moon star house home hall mills wells waters ford major minor senior junior
early light dark sweet low high new fair free close savage noble self hardy handy ready quick swift smart
bright keen merry list sales blunt cross king bishop baker cook carpenter mason butler porter driver farmer
fisher hunter miller potter shepherd taylor turner walker weaver carter cooper archer knight page judge
""".split())
